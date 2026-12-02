"""Small, atomic per-unit checkpoints; no image Base64 or provider secrets."""

from __future__ import annotations

import json
import re
from typing import Any

from .payload import atomic_bytes, payload_dir

_UNIT = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def read_checkpoint(job_id: str, unit: str) -> dict[str, Any]:
    if not _UNIT.fullmatch(unit):
        raise ValueError("invalid checkpoint unit")
    path = payload_dir(job_id) / "checkpoints" / f"{unit}.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def write_checkpoint(job_id: str, unit: str, value: dict[str, Any]) -> None:
    if not _UNIT.fullmatch(unit):
        raise ValueError("invalid checkpoint unit")
    atomic_bytes(
        payload_dir(job_id) / "checkpoints" / f"{unit}.json",
        json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8"),
    )
