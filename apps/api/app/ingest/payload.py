"""Durable sources and atomic task checkpoints.

Original uploads are evidence, not disposable queue payload.  Registered V3
jobs reference data/sources/documents/<id>/original.*; legacy file-* payloads
remain readable and are likewise never removed on finish/cancel/retry.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from ..config import DATA_DIR
from ..models import new_id, utcnow

JOBS_DIR = DATA_DIR / "jobs"
_META_LOCK = threading.RLock()
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def payload_dir(job_id: str) -> Path:
    """获取任务载荷目录。"""
    if not _SAFE_ID.fullmatch(job_id):
        raise ValueError("invalid job_id")
    return JOBS_DIR / job_id


def data_path(relative: str) -> Path:
    """Resolve a stored relative path without allowing traversal/symlink escape."""
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("invalid stored path")
    resolved = (DATA_DIR / path).resolve()
    if not resolved.is_relative_to(DATA_DIR.resolve()):
        raise ValueError("invalid stored path")
    return resolved


def atomic_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{new_id()}.tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        temporary.unlink(missing_ok=True)


def save_source(document_id: str, source_name: str, content: bytes) -> str:
    """Save a permanent original before creating/dispatching its database job."""
    if not _SAFE_ID.fullmatch(document_id):
        raise ValueError("invalid document_id")
    suffix = Path(source_name).suffix.lower()
    if suffix not in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}:
        raise ValueError("unsupported source format")
    relative = f"sources/documents/{document_id}/original{suffix}"
    path = data_path(relative)
    if path.exists():
        if hashlib.sha256(path.read_bytes()).digest() != hashlib.sha256(content).digest():
            raise ValueError("original source is immutable")
        return relative
    atomic_bytes(path, content)
    return relative


def save_payload_reference(
    job_id: str,
    *,
    original_file_path: str,
    source_name: str,
    subject: str,
    mode: str = "full",
    extra: dict[str, Any] | None = None,
) -> None:
    path = data_path(original_file_path)
    if not path.is_file():
        raise ValueError("original source is missing")
    meta = {
        "source_name": source_name,
        "subject": subject,
        "mode": mode,
        "original_file_path": original_file_path,
        "files": [{"name": source_name, "source_path": original_file_path, "kind": None, "pages": 0}],
        "created_at": utcnow().isoformat() + "Z",
    }
    meta.update(extra or {})
    _write_meta(job_id, meta)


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
        atomic_bytes(target / stored, data)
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
        "created_at": utcnow().isoformat() + "Z",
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
        source = str(entry.get("source_path") or "")
        try:
            if source:
                path = data_path(source)
            elif stored and Path(stored).name == stored:
                path = folder / stored
            else:
                continue
        except ValueError:
            continue
        if not path.is_file():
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
    atomic_bytes(target / "meta.json", json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8"))


def update_meta(job_id: str, updates: dict[str, Any]) -> None:
    """更新任务元数据（合并现有值）。"""
    with _META_LOCK:
        meta = read_meta(job_id)
        meta.update(updates)
        _write_meta(job_id, meta)


def cleanup_payload(job_id: str) -> None:
    """Compatibility no-op: sources, responses, figures and runs are retained.

    Deletion/retention of evidence needs a separate explicit lifecycle action;
    completion or cancellation is not authorization to remove the original.
    """
    payload_dir(job_id)  # Validate the identifier, even for the no-op.
