"""Controlled request snapshots, addressed only by internal opaque request ID."""

from __future__ import annotations

import io
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from .redaction import redact

_ID = re.compile(r"^[a-f0-9]{32}$")
MAX_DEBUG_BYTES = 512 * 1024
ALLOWED_FILES = frozenset({"request.json", "response.json", "metadata.json"})


class DebugUnavailable(RuntimeError):
    pass


class DebugStore:
    def __init__(self, root: Path | None = None):
        if root is None:
            from ..config import DEBUG_DIR

            root = DEBUG_DIR / "ai-requests"
        self.root = root.resolve()

    def _directory(self, request_id: str, *, create: bool = False) -> Path:
        if not _ID.fullmatch(request_id):
            raise ValueError("invalid internal request ID")
        if create:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory = self.root / request_id
        if directory.is_symlink():
            raise DebugUnavailable("debug snapshot is not available")
        if create:
            directory.mkdir(exist_ok=True, mode=0o700)
        if directory.resolve().parent != self.root:
            raise DebugUnavailable("debug snapshot is not available")
        return directory

    def write(self, request_id: str, filename: str, value: Any, *, secrets: tuple[str, ...] = ()) -> None:
        if filename not in ALLOWED_FILES:
            raise ValueError("invalid debug snapshot name")
        safe = redact(value, secrets=secrets, text_limit=MAX_DEBUG_BYTES // 2)
        content = json.dumps(safe, ensure_ascii=False, allow_nan=False, indent=2).encode()
        if len(content) > MAX_DEBUG_BYTES:
            content = json.dumps({"truncated": True, "original_redacted_bytes": len(content),
                                  "preview": content[:MAX_DEBUG_BYTES // 2].decode("utf-8", errors="replace")},
                                 ensure_ascii=False).encode()
        directory = self._directory(request_id, create=True)
        path = directory / filename
        if path.is_symlink():
            raise DebugUnavailable("debug snapshot is not available")
        fd, temporary = tempfile.mkstemp(prefix=".snapshot-", dir=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def read(self, request_id: str) -> dict[str, Any]:
        directory = self._directory(request_id)
        result: dict[str, Any] = {}
        for filename in sorted(ALLOWED_FILES):
            path = directory / filename
            if path.is_symlink():
                raise DebugUnavailable("debug snapshot is not available")
            try:
                if path.stat().st_size > MAX_DEBUG_BYTES:
                    raise DebugUnavailable("debug snapshot exceeds the configured limit")
                result[filename.removesuffix(".json")] = redact(json.loads(path.read_text()), text_limit=MAX_DEBUG_BYTES // 2)
            except FileNotFoundError:
                continue
        if not result:
            raise FileNotFoundError(request_id)
        # Only content and logical filenames, never absolute filesystem paths.
        return {"request_id": request_id, **result}

    def exists(self, request_id: str) -> bool:
        try:
            directory = self._directory(request_id)
            return any((directory / name).is_file() and not (directory / name).is_symlink() for name in ALLOWED_FILES)
        except (ValueError, OSError, DebugUnavailable):
            return False

    def zip(self, request_id: str) -> bytes:
        snapshot = self.read(request_id)  # Redact again on read, including legacy files.
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, value in snapshot.items():
                if name == "request_id":
                    continue
                archive.writestr(f"{name}.json", json.dumps(value, ensure_ascii=False, indent=2))
        return output.getvalue()
