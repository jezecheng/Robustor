"""Payload 存取：统一存储到 data/jobs/<job_id>/。

提供：
- save_payload()     保存任务载荷
- read_payload()     读取任务载荷
- cleanup_payload()  清理任务载荷（保留 meta.json）
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..config import DATA_DIR
from ..models import utcnow

JOBS_DIR = DATA_DIR / "jobs"


def payload_dir(job_id: str) -> Path:
    """获取任务载荷目录。"""
    return JOBS_DIR / job_id


def save_payload(
    job_id: str,
    *,
    files: list[tuple[str, bytes]],
    source_name: str,
    subject: str,
    mode: str = "full",
    extra: dict[str, Any] | None = None,
) -> None:
    """保存任务载荷。
    
    Args:
        job_id: 任务 ID
        files: 文件列表，每项为 (文件名, 文件内容)
        source_name: 来源名称
        subject: 学科
        mode: 导入模式 ("full" | "wrong")
        extra: 额外元数据
    """
    target = payload_dir(job_id)
    target.mkdir(parents=True, exist_ok=True)

    entries: list[dict[str, Any]] = []
    for index, (name, data) in enumerate(files, start=1):
        stored = f"file-{index:03d}{Path(name).suffix.lower()}"
        (target / stored).write_bytes(data)
        entries.append({
            "name": name,
            "stored": stored,
            "kind": None,
            "pages": 0,
        })

    meta: dict[str, Any] = {
        "source_name": source_name,
        "subject": subject,
        "mode": mode,
        "files": entries,
        "created_at": utcnow().isoformat(),
    }
    if extra:
        meta.update(extra)

    _write_meta(job_id, meta)


def read_payload(job_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """读取任务载荷。
    
    Returns:
        (meta, files) 其中 files 是 [{"name": str, "data": bytes}, ...]
    """
    folder = payload_dir(job_id)
    meta = read_meta(job_id)
    files: list[dict[str, Any]] = []

    for entry in meta.get("files") or []:
        if not isinstance(entry, dict):
            continue
        stored = str(entry.get("stored") or "")
        path = folder / stored
        if not stored or not path.exists():
            continue
        files.append({
            "name": str(entry.get("name") or stored),
            "data": path.read_bytes(),
        })

    return meta, files


def read_meta(job_id: str) -> dict[str, Any]:
    """读取任务元数据。"""
    path = payload_dir(job_id) / "meta.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_meta(job_id: str, meta: dict[str, Any]) -> None:
    """写入任务元数据。"""
    target = payload_dir(job_id)
    target.mkdir(parents=True, exist_ok=True)
    (target / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def update_meta(job_id: str, updates: dict[str, Any]) -> None:
    """更新任务元数据（合并现有值）。"""
    meta = read_meta(job_id)
    meta.update(updates)
    _write_meta(job_id, meta)


def cleanup_payload(job_id: str) -> None:
    """清理任务载荷（删除原始文件，保留 meta.json）。"""
    for path in payload_dir(job_id).glob("file-*"):
        path.unlink(missing_ok=True)
