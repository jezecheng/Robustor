"""标准答案上传与匹配服务。

上传标准答案文件（PDF/图片），使用 VLM 识别答案内容，
匹配到对应题目后自动写入 answer 字段并锁定。
"""

from __future__ import annotations

import base64
import re
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import timezone
from typing import Any

from sqlalchemy.orm import Session

from ..models import Document, Problem, utcnow
from .content import iter_parts
from .errors import WorkflowError
from .fields import canonical_path, changed_paths, is_locked
from .guards import ensure_draft, retained_problem_filter
from .service import _content, _fields, _meta, _save_canonical, _sync_derived, read_analysis, record_audit

# 标准答案识别的 prompt
STANDARD_ANSWER_SYSTEM = """你是一个试卷答案识别专家。你的任务是从标准答案图片中识别出每道题的答案。

输出要求：
1. 返回 JSON 格式，包含 answers 数组
2. 每个答案包含：number（题号）、answer（答案内容）、part_answers（小问答案，可选）
3. 题号格式保持与原文一致（如 "1"、"一"、"第1题" 等）
4. 答案内容使用 LaTeX 格式表示数学公式
5. 如果有多个小问，part_answers 是数组，每项包含 number 和 answer

示例输出：
{
  "answers": [
    {"number": "1", "answer": "A"},
    {"number": "2", "answer": "B", "part_answers": [
      {"number": "(1)", "answer": "$x=2$"},
      {"number": "(2)", "answer": "$y=3$"}
    ]},
    {"number": "3", "answer": "略（见解析）"}
  ]
}
"""

STANDARD_ANSWER_USER = """请识别这张标准答案图片中的所有题目答案。

注意：
1. 准确识别题号和答案
2. 区分大题和小问
3. 数学公式使用 LaTeX 格式
4. 如果答案是选择题，直接返回选项字母
5. 如果答案较长，可以简化为关键要点

请返回 JSON 格式的答案列表。"""


@dataclass
class AnswerMatch:
    """单题答案匹配结果。"""
    problem_id: str
    problem_number: str
    matched: bool
    answer: str | None = None
    part_answers: list[dict[str, Any]] = field(default_factory=list)
    source_number: str | None = None  # 答案文件中的原始题号
    locked: bool = False
    error: str | None = None


@dataclass
class StandardAnswerResult:
    """标准答案处理结果。"""
    total_recognized: int
    total_matched: int
    total_locked: int
    matches: list[AnswerMatch]
    unmatched_answers: list[dict[str, Any]]  # 未能匹配到题目的答案
    errors: list[str]


def _normalize_number(number: str) -> str:
    """规范化题号用于匹配。"""
    if not number:
        return ""
    # 移除常见前缀
    number = re.sub(r'^(第|题|问|No\.?|Q\.?)\s*', '', str(number), flags=re.IGNORECASE)
    # 中文数字转阿拉伯数字
    cn_nums = {'一': '1', '二': '2', '三': '3', '四': '4', '五': '5',
               '六': '6', '七': '7', '八': '8', '九': '9', '十': '10',
               '十一': '11', '十二': '12', '十三': '13', '十四': '14', '十五': '15'}
    for cn, ar in cn_nums.items():
        if number == cn:
            number = ar
            break
    # 移除尾部标点
    number = re.sub(r'[.、．:：)\]）】]+$', '', number)
    return number.strip()


def _match_problem_number(source_number: str, problems: Sequence[Problem]) -> Problem | None:
    """根据题号匹配题目。"""
    normalized_source = _normalize_number(source_number)
    if not normalized_source:
        return None
    
    for problem in problems:
        problem_num = _normalize_number(problem.number or "")
        if problem_num == normalized_source:
            return problem
    
    # 尝试数字匹配
    try:
        source_int = int(re.search(r'\d+', normalized_source).group())
        for problem in problems:
            problem_num = _normalize_number(problem.number or "")
            try:
                if int(re.search(r'\d+', problem_num).group()) == source_int:
                    return problem
            except (AttributeError, ValueError):
                continue
    except (AttributeError, ValueError):
        pass
    
    return None


def _match_part_number(source_number: str, parts: list[dict[str, Any]]) -> dict[str, Any] | None:
    """匹配小问。"""
    normalized = _normalize_number(source_number)
    if not normalized:
        return None
    
    for part in parts:
        part_num = _normalize_number(part.get("number", ""))
        if part_num == normalized:
            return part
    
    return None


def _apply_answer_to_problem(
    session: Session,
    problem: Problem,
    answer_data: dict[str, Any],
    actor_id: str | None,
) -> tuple[bool, str | None]:
    """将答案写入题目并锁定。
    
    Returns:
        (success, error_message)
    """
    from .analysis import patch_analysis
    
    content = _content(problem)
    meta = _meta(problem)
    fields = _fields(meta)
    
    # 检查 answer 是否已锁定
    if is_locked(meta, "answer"):
        return False, "答案字段已锁定"
    
    # 准备答案数据
    analysis_patch: dict[str, Any] = {}
    
    # 主答案
    main_answer = answer_data.get("answer", "")
    if main_answer:
        analysis_patch["answer"] = main_answer
    
    # 小问答案
    part_answers = answer_data.get("part_answers", [])
    matched_parts: list[dict[str, Any]] = []
    if part_answers:
        parts = list(iter_parts(content))
        if parts:
            for part_answer in part_answers:
                part = _match_part_number(part_answer.get("number", ""), parts)
                if part and part.get("part_id"):
                    matched_parts.append({
                        "part_id": part["part_id"],
                        "answer": part_answer.get("answer", ""),
                    })
            if matched_parts:
                analysis_patch["parts"] = matched_parts
    
    if not analysis_patch:
        return False, "无有效答案内容"
    
    try:
        # 读取当前分析数据
        before = read_analysis(session, problem)
        
        # 应用 patch
        from .errors import InvalidPatch
        try:
            after = patch_analysis(before, analysis_patch, content)
        except InvalidPatch as exc:
            return False, str(exc)
        
        # 获取变更路径
        paths = changed_paths(before, after)
        if not paths:
            return False, "答案内容与现有内容相同"
        
        # 更新版本和来源信息
        now = utcnow().replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
        document = session.get(Document, problem.document_id)
        revision = int(problem.revision or 0) + 1
        versions = [entry.get("version", 0) for entry in fields.values() if isinstance(entry, dict)]
        field_revision = max(revision, max((value for value in versions if isinstance(value, int) and not isinstance(value, bool)), default=0) + 1)
        
        # 更新字段元数据（来源和锁定）
        for path in paths:
            path = canonical_path(path)
            entry = deepcopy(fields.get(path) or {})
            if not isinstance(entry, dict):
                entry = {}
            entry.update(
                version=field_revision,
                source="standard_answer",
                actor_id=actor_id,
                updated_at=now,
                locked=True,
                locked_at=now,
                locked_by=actor_id,
            )
            fields[path] = entry
        
        problem.field_meta_json = meta
        problem.revision = revision
        document.revision = int(document.revision or 0) + 1
        
        # 保存分析数据
        _save_canonical(session, problem, after)
        _sync_derived(session, problem, after)
        
        problem.analyzed_at = utcnow()
        
        record_audit(
            session, "problem.standard_answer.apply",
            actor_id=actor_id,
            document_id=document.id,
            problem_id=problem.id,
            detail={"answer": main_answer[:100] if main_answer else None, "paths": list(paths), "has_parts": bool(matched_parts)},
        )
        
        return True, None
        
    except Exception as exc:
        return False, str(exc)


async def recognize_standard_answers(
    image_data: bytes,
    vlm_factory,
) -> list[dict[str, Any]]:
    """使用 VLM 识别标准答案图片。"""
    vlm = vlm_factory()
    
    # 编码图片
    b64 = base64.b64encode(image_data).decode("ascii")
    
    try:
        payload = vlm.complete_json(
            STANDARD_ANSWER_SYSTEM,
            STANDARD_ANSWER_USER,
            scene="standard_answer_recognition",
            images=[("image/png", image_data)],
        )
        
        answers = payload.get("answers", [])
        if not isinstance(answers, list):
            answers = []
        
        return answers
        
    except Exception as exc:
        raise WorkflowError(500, "recognition_failed", f"答案识别失败: {exc}")


def apply_standard_answers(
    session: Session,
    document_id: str,
    answers: list[dict[str, Any]],
    actor_id: str | None,
) -> StandardAnswerResult:
    """将识别到的答案应用到文档的题目中。"""
    document = ensure_draft(session, document_id)
    
    # 获取所有保留的题目
    problems = list(session.query(Problem).filter(
        Problem.document_id == document_id,
        retained_problem_filter(),
    ).order_by(Problem.order_index, Problem.id).all())
    
    matches: list[AnswerMatch] = []
    unmatched: list[dict[str, Any]] = []
    total_locked = 0
    errors: list[str] = []
    
    for answer_data in answers:
        source_number = str(answer_data.get("number", ""))
        problem = _match_problem_number(source_number, problems)
        
        if problem is None:
            unmatched.append(answer_data)
            continue
        
        # 检查是否已匹配过
        if any(m.problem_id == problem.id for m in matches):
            errors.append(f"题号 {source_number} 重复匹配到同一题目")
            continue
        
        success, error = _apply_answer_to_problem(
            session, problem, answer_data, actor_id
        )
        
        match = AnswerMatch(
            problem_id=problem.id,
            problem_number=problem.number or "",
            matched=True,
            answer=answer_data.get("answer"),
            part_answers=answer_data.get("part_answers", []),
            source_number=source_number,
            locked=success,
            error=error,
        )
        matches.append(match)
        
        if success:
            total_locked += 1
    
    session.flush()
    
    return StandardAnswerResult(
        total_recognized=len(answers),
        total_matched=len(matches),
        total_locked=total_locked,
        matches=matches,
        unmatched_answers=unmatched,
        errors=errors,
    )
