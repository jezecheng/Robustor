"""Anki .apkg 生成模块 —— 将错题导出为 Anki 卡片格式。"""

from __future__ import annotations

import hashlib
import html
import json
import math
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

import genanki

if TYPE_CHECKING:
    from .schemas import ExportConfig, ProblemOut

# 固定 model_id 和 deck_id 以确保 Anki 能正确识别更新
ROBUSTOR_MODEL_ID = 1607392319  # 固定值，genanki 要求
ROBUSTOR_DECK_ID = 2059400110  # 固定值，genanki 要求

# CSS 样式
CARD_CSS = """
.robustor-card {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    font-size: 16px;
    line-height: 1.6;
    color: #333;
    max-width: 800px;
    margin: 0 auto;
    padding: 20px;
}

.tags {
    margin-bottom: 12px;
}

.tags span {
    display: inline-block;
    padding: 2px 8px;
    margin-right: 6px;
    border-radius: 4px;
    font-size: 12px;
    background: #e8f4f8;
    color: #0077b6;
}

.tags .subject {
    background: #fff3cd;
    color: #856404;
}

.stem {
    font-size: 18px;
    margin-bottom: 16px;
    white-space: pre-wrap;
}

.images img {
    max-width: 100%;
    height: auto;
    margin: 8px 0;
    border-radius: 4px;
    box-shadow: 0 2px 4px rgba(0,0,0,0.1);
}

.section {
    margin: 16px 0;
    padding: 12px 16px;
    border-radius: 8px;
    background: #f8f9fa;
}

.section h4 {
    margin: 0 0 8px 0;
    font-size: 14px;
    color: #666;
}

.section.correct {
    background: #d4edda;
    border-left: 4px solid #28a745;
}

.section.wrong {
    background: #f8d7da;
    border-left: 4px solid #dc3545;
}

.section.knowledge {
    background: #e2e3f3;
    border-left: 4px solid #6c757d;
}

.section ul {
    margin: 0;
    padding-left: 20px;
}

.section li {
    margin: 4px 0;
}

/* MathJax 兼容 */
.MathJax, mjx-container {
    font-size: 100% !important;
}

.ai-notice {
    display: inline-block;
    margin-bottom: 8px;
    padding: 3px 10px;
    border-radius: 999px;
    background: #fff3cd;
    color: #8a5a00;
    font-size: 12px;
    font-weight: 600;
}
"""

# 正面模板
FRONT_TEMPLATE = """
<div class="robustor-card front">
    <div class="tags">
        <span class="subject">{{Subject}}</span>
        {{#Knowledge}}<span class="knowledge">{{Knowledge}}</span>{{/Knowledge}}
    </div>
    <div class="stem">{{Stem}}</div>
    <div class="images">{{Images}}</div>
</div>
"""

# 背面模板
BACK_TEMPLATE = """
<div class="robustor-card back">
    {{FrontSide}}
    <hr>
    {{#Answer}}
    <div class="section correct">
        <h4>✅ 正确答案</h4>
        <div>{{Answer}}</div>
    </div>
    {{/Answer}}
    {{#Wrong}}
    <div class="section wrong">
        <h4>❌ 我的错解</h4>
        <div>{{Wrong}}</div>
    </div>
    {{/Wrong}}
    {{#KnowledgeList}}
    <div class="section knowledge">
        <h4>📚 知识点</h4>
        <ul>{{KnowledgeList}}</ul>
    </div>
    {{/KnowledgeList}}
</div>
"""

# Anki Note 模型定义
ROBUSTOR_MODEL = genanki.Model(
    ROBUSTOR_MODEL_ID,
    "Robustor 错题卡片",
    fields=[
        {"name": "ID"},  # 题目 ID，用于去重
        {"name": "Subject"},
        {"name": "Knowledge"},  # 单个主知识点
        {"name": "Stem"},
        {"name": "Images"},
        {"name": "Answer"},
        {"name": "Wrong"},
        {"name": "KnowledgeList"},  # 所有知识点列表 HTML
    ],
    templates=[
        {
            "name": "错题卡片",
            "qfmt": FRONT_TEMPLATE,
            "afmt": BACK_TEMPLATE,
        },
    ],
    css=CARD_CSS,
)

# 学科名称映射
SUBJECT_NAMES = {
    "math": "数学",
    "physics": "物理",
    "chemistry": "化学",
    "biology": "生物",
    "chinese": "语文",
    "english": "英语",
    "history": "历史",
    "geography": "地理",
    "politics": "政治",
}


def _escape_html(text: str) -> str:
    """HTML 转义，同时保留 LaTeX 格式。"""
    if not text:
        return ""
    # 保留 LaTeX 公式，转义其他内容
    # Anki 支持 MathJax，$$...$$ 和 \(...\) 格式会自动渲染
    return html.escape(text).replace("\n", "<br>")


def _wrap_latex(text: str) -> str:
    """将 LaTeX 文本包装为 MathJax 可识别的格式。
    
    假设整段是 LaTeX，包装为 \\(...\\) 或 $$...$$
    如果文本中已有 $ 符号，则保持原样。
    """
    if not text:
        return ""
    # 如果已经有 LaTeX 标记，保持原样
    if "$" in text or "\\(" in text or "\\[" in text:
        return _escape_html(text)
    # 简单文本，不包装
    if not any(c in text for c in ["\\", "^", "_", "{", "}"]):
        return _escape_html(text)
    # 包含 LaTeX 命令，包装为行内公式
    return f"\\({_escape_html(text)}\\)"


def _generate_guid(problem_id: str) -> str:
    """基于题目 ID 生成稳定的 GUID，确保重复导出时 Anki 能识别为同一张卡片。"""
    return hashlib.md5(f"robustor:{problem_id}".encode()).hexdigest()[:10]


def _build_tags(problem: ProblemOut, include_tags: bool) -> list[str]:
    """构建 Anki 标签列表。"""
    tags = [f"Robustor::{SUBJECT_NAMES.get(problem.subject, problem.subject)}"]
    if include_tags:
        for tag in problem.tags:
            if tag.type == "knowledge":
                # 层级标签：Robustor::数学::知识点名
                tag_path = f"Robustor::{SUBJECT_NAMES.get(problem.subject, problem.subject)}::{tag.name}"
                tags.append(tag_path.replace(" ", "_"))
    return tags


def _analysis_payload(problem: ProblemOut) -> dict | None:
    """取出 analysis solution 里的结构化 JSON，兼容损坏数据。"""
    for sol in problem.solutions:
        if sol.kind != "analysis" or not sol.latex:
            continue
        try:
            parsed = json.loads(sol.latex)
        except (TypeError, ValueError):
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _answer_text(problem: ProblemOut) -> str:
    """选取真正的答案文本：reference/correction → ai → analysis 里的 answer 字段。

    不能直接把 analysis 的 JSON 当答案展示。
    """
    for sol in problem.solutions:
        if sol.kind in ("reference", "correction") and sol.latex:
            return sol.latex
    for sol in problem.solutions:
        if sol.kind == "ai" and sol.latex:
            return sol.latex
    payload = _analysis_payload(problem)
    if payload:
        return str(payload.get("answer") or "").strip()
    return ""


def _ai_confidence(problem: ProblemOut) -> float | None:
    """AI 自评信心指数：优先 analysis payload.confidence，旧数据回退 Solution.confidence。"""
    payload = _analysis_payload(problem)
    if payload is None:
        return None
    try:
        number = float(payload.get("confidence"))
    except (TypeError, ValueError):
        number = float("nan")
    if math.isfinite(number):
        return min(1.0, max(0.01, number))
    for sol in problem.solutions:
        if sol.kind == "analysis" and sol.confidence:
            return min(1.0, max(0.01, sol.confidence))
    return None


def _ai_notice(problem: ProblemOut) -> str:
    """AI 生成答案的醒目标识；人工校正过则不展示。"""
    if problem.analysis_source == "manual":
        return ""
    confidence = _ai_confidence(problem)
    if confidence is None:
        return ""
    return (
        '<div class="ai-notice">🤖 答案由 AI 生成 · '
        f"信心指数 {round(confidence * 100)}%</div>"
    )


def _build_note(
    problem: ProblemOut,
    config: ExportConfig,
    media_files: list[tuple[str, str]],
) -> genanki.Note:
    """构建单个 Anki Note。
    
    Args:
        problem: 题目数据
        config: 导出配置
        media_files: (原始路径, 媒体文件名) 元组列表
    """
    # 题干
    stem = ""
    if "stem" in config.front:
        stem = _wrap_latex(problem.stem_latex or problem.stem_text)
    
    # 图片 HTML
    images_html = ""
    if "images" in config.front:
        for _original, media_name in media_files:
            images_html += f'<img src="{media_name}">'
    
    # 正确答案
    answer = ""
    if "answer" in config.back:
        text = _answer_text(problem)
        if text:
            answer = _ai_notice(problem) + _wrap_latex(text)
    
    # 我的错解
    wrong = ""
    if "wrong" in config.back:
        for sol in problem.solutions:
            if sol.kind == "student":
                wrong = _wrap_latex(sol.latex)
                break
    
    # 知识点
    knowledge_tags = [tag for tag in problem.tags if tag.type == "knowledge"]
    primary_knowledge = knowledge_tags[0].name if knowledge_tags else ""
    
    knowledge_list_html = ""
    if "knowledge" in config.back and knowledge_tags:
        knowledge_list_html = "".join(
            f"<li>{_escape_html(tag.name)}</li>" for tag in knowledge_tags
        )
    
    # 学科名称
    subject_name = SUBJECT_NAMES.get(problem.subject, problem.subject)
    
    note = genanki.Note(
        model=ROBUSTOR_MODEL,
        fields=[
            problem.id,
            subject_name,
            _escape_html(primary_knowledge),
            stem,
            images_html,
            answer,
            wrong,
            knowledge_list_html,
        ],
        guid=_generate_guid(problem.id),
        tags=_build_tags(problem, config.include_tags),
    )
    return note


def generate_preview_html(problem: ProblemOut, config: ExportConfig) -> tuple[str, str]:
    """生成预览用的 HTML（正面和背面）。"""
    # 题干
    stem = ""
    if "stem" in config.front:
        stem = _wrap_latex(problem.stem_latex or problem.stem_text)
    
    # 图片占位符
    images_html = ""
    if "images" in config.front and problem.images:
        images_html = f'<div style="color:#666;font-style:italic;">[{len(problem.images)} 张图片]</div>'
    
    # 知识点
    knowledge_tags = [tag for tag in problem.tags if tag.type == "knowledge"]
    primary_knowledge = knowledge_tags[0].name if knowledge_tags else ""
    subject_name = SUBJECT_NAMES.get(problem.subject, problem.subject)
    
    # 正面 HTML
    front_html = f"""
<style>{CARD_CSS}</style>
<div class="robustor-card front">
    <div class="tags">
        <span class="subject">{_escape_html(subject_name)}</span>
        {f'<span class="knowledge">{_escape_html(primary_knowledge)}</span>' if primary_knowledge else ''}
    </div>
    <div class="stem">{stem}</div>
    <div class="images">{images_html}</div>
</div>
"""
    
    # 正确答案
    answer = ""
    if "answer" in config.back:
        text = _answer_text(problem)
        if text:
            answer = _ai_notice(problem) + _wrap_latex(text)
    
    # 我的错解
    wrong = ""
    if "wrong" in config.back:
        for sol in problem.solutions:
            if sol.kind == "student":
                wrong = _wrap_latex(sol.latex)
                break
    
    # 知识点列表
    knowledge_list_html = ""
    if "knowledge" in config.back and knowledge_tags:
        knowledge_list_html = "".join(
            f"<li>{_escape_html(tag.name)}</li>" for tag in knowledge_tags
        )
    
    # 背面 HTML
    back_sections = []
    if answer:
        back_sections.append(f'''
    <div class="section correct">
        <h4>✅ 正确答案</h4>
        <div>{answer}</div>
    </div>''')
    if wrong:
        back_sections.append(f'''
    <div class="section wrong">
        <h4>❌ 我的错解</h4>
        <div>{wrong}</div>
    </div>''')
    if knowledge_list_html:
        back_sections.append(f'''
    <div class="section knowledge">
        <h4>📚 知识点</h4>
        <ul>{knowledge_list_html}</ul>
    </div>''')
    
    back_html = f"""
<style>{CARD_CSS}</style>
<div class="robustor-card back">
    {front_html}
    <hr>
    {''.join(back_sections)}
</div>
"""
    
    return front_html, back_html


def generate_apkg(
    problems: list[ProblemOut],
    config: ExportConfig,
    data_dir: Path,
    deck_name: str = "Robustor 错题本",
) -> bytes:
    """生成 .apkg 文件并返回字节内容。
    
    Args:
        problems: 题目列表
        config: 导出配置
        data_dir: 数据目录（用于读取图片）
        deck_name: Anki 牌组名称
    
    Returns:
        .apkg 文件的字节内容
    """
    # 根据分组方式确定牌组名
    if config.group_by == "subject":
        # 按科目分组时，每个科目一个子牌组
        decks: dict[str, genanki.Deck] = {}
        for problem in problems:
            subject_name = SUBJECT_NAMES.get(problem.subject, problem.subject)
            full_name = f"{deck_name}::{subject_name}"
            if full_name not in decks:
                # 基于名称生成稳定的 deck_id
                deck_id = int(hashlib.md5(full_name.encode()).hexdigest()[:8], 16)
                decks[full_name] = genanki.Deck(deck_id, full_name)
    elif config.group_by == "knowledge":
        # 按知识点分组
        decks = {}
        for problem in problems:
            knowledge_tags = [tag for tag in problem.tags if tag.type == "knowledge"]
            if knowledge_tags:
                tag_name = knowledge_tags[0].name
            else:
                tag_name = "未分类"
            subject_name = SUBJECT_NAMES.get(problem.subject, problem.subject)
            full_name = f"{deck_name}::{subject_name}::{tag_name}"
            if full_name not in decks:
                deck_id = int(hashlib.md5(full_name.encode()).hexdigest()[:8], 16)
                decks[full_name] = genanki.Deck(deck_id, full_name)
    else:
        # 按文档或默认：单一牌组
        deck_id = ROBUSTOR_DECK_ID
        decks = {deck_name: genanki.Deck(deck_id, deck_name)}
    
    # 收集媒体文件
    media_paths: list[str] = []
    
    # 为每个题目创建 Note
    for problem in problems:
        # 处理图片
        problem_media: list[tuple[str, str]] = []
        if "images" in config.front:
            for idx, img in enumerate(problem.images):
                if img.image_path:
                    abs_path = data_dir / img.image_path
                    if abs_path.exists():
                        # 生成唯一的媒体文件名
                        media_name = f"robustor_{problem.id}_{idx}.jpg"
                        problem_media.append((str(abs_path), media_name))
                        media_paths.append(str(abs_path))
        
        note = _build_note(problem, config, problem_media)
        
        # 确定该题目属于哪个牌组
        if config.group_by == "subject":
            subject_name = SUBJECT_NAMES.get(problem.subject, problem.subject)
            deck_key = f"{deck_name}::{subject_name}"
        elif config.group_by == "knowledge":
            knowledge_tags = [tag for tag in problem.tags if tag.type == "knowledge"]
            tag_name = knowledge_tags[0].name if knowledge_tags else "未分类"
            subject_name = SUBJECT_NAMES.get(problem.subject, problem.subject)
            deck_key = f"{deck_name}::{subject_name}::{tag_name}"
        else:
            deck_key = deck_name
        
        decks[deck_key].add_note(note)
    
    # 创建 Package
    package = genanki.Package(list(decks.values()))
    
    # 添加媒体文件
    if media_paths:
        package.media_files = media_paths
    
    # 写入临时文件
    with tempfile.NamedTemporaryFile(suffix=".apkg", delete=False) as tmp:
        tmp_path = tmp.name
    
    try:
        package.write_to_file(tmp_path)
        with open(tmp_path, "rb") as f:
            return f.read()
    finally:
        # 清理临时文件
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
