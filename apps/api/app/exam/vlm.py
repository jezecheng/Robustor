"""试卷结构化专用的多模态调用封装。"""

from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.orm import Session

from ..ai_config import effective
from ..pipeline.providers.chat import chat_endpoint, parse_json_object
from ..usage import record_ai_usage

PAGE_TIMEOUT = 300.0
SOLUTION_TIMEOUT = 180.0

_VALID_ESCAPES = {'"', "\\"}


def _escape_latex_backslashes(text: str) -> str:
    """把 JSON 字符串里未转义的 LaTeX 反斜杠（\\frac、\\triangle）补成 \\\\。

    成对的 \\\\ 和 \\" 原样保留；其余单个反斜杠一律视为 LaTeX 命令。
    """
    out: list[str] = []
    i = 0
    length = len(text)
    while i < length:
        char = text[i]
        if char != "\\":
            out.append(char)
            i += 1
            continue
        nxt = text[i + 1] if i + 1 < length else ""
        if nxt in _VALID_ESCAPES:
            out.append(char + nxt)
            i += 2
        else:
            out.append("\\\\")
            i += 1
    return "".join(out)


def _parse_lenient(text: str) -> dict[str, Any]:
    """模型常在 JSON 字符串里直接写 LaTeX 反斜杠，导致严格解析失败时做一次修补重试。"""
    try:
        return parse_json_object(text)
    except json.JSONDecodeError:
        return parse_json_object(_escape_latex_backslashes(text))


class ExamVLM:
    def __init__(
        self,
        config_session: Session,
        usage_session: Session | None = None,
        *,
        document_id: str | None = None,
    ) -> None:
        cfg = effective(config_session)
        if not cfg.get("api_key"):
            raise RuntimeError("未配置可用的 AI Key，请先在设置页配置视觉模型")
        self.base_url = cfg["base_url"]
        self.model = cfg["model"]
        self.api_key = cfg["api_key"]
        self.provider_name = cfg.get("provider_name") or "未命名配置"
        self.provider_id = cfg.get("provider_id")
        self.usage_session = usage_session
        self.document_id = document_id

    def _report(
        self,
        scene: str,
        started: float,
        success: bool,
        usage: dict | None,
        error: str | None,
    ) -> None:
        kwargs = dict(
            scene=scene,
            provider_name=self.provider_name,
            provider_id=self.provider_id,
            model=self.model,
            document_id=self.document_id,
            success=success,
            latency_ms=int((time.perf_counter() - started) * 1000),
            error=error,
            usage=usage,
        )
        if self.usage_session is not None:
            record_ai_usage(self.usage_session, **kwargs)
            return
        # 未显式传入会话时自建一条，避免用量记录被跳过；写入失败不影响主流程。
        from ..db import SessionLocal

        with SessionLocal() as session:
            record_ai_usage(session, **kwargs)

    def complete_json(
        self,
        system: str,
        user: str,
        *,
        scene: str,
        images: list[tuple[str, bytes]] | None = None,
        timeout: float = PAGE_TIMEOUT,
    ) -> dict[str, Any]:
        content: list[dict[str, Any]] = [{"type": "text", "text": user}]
        for mime, data in images or []:
            encoded = base64.b64encode(data).decode()
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{encoded}"},
                }
            )
        payload = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
        }
        started = time.perf_counter()
        usage: dict | None = None
        try:
            response = httpx.post(
                chat_endpoint(self.base_url),
                json=payload,
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=timeout,
            )
            response.raise_for_status()
            body = response.json()
            usage = body.get("usage")
            text = body["choices"][0]["message"]["content"]
            data = _parse_lenient(text)
        except Exception as exc:  # noqa: BLE001 - 统一转成业务错误
            self._report(scene, started, False, usage, f"{type(exc).__name__}: {exc}")
            raise RuntimeError(f"AI 调用失败（{scene}）：{type(exc).__name__}: {exc}") from exc
        self._report(scene, started, True, usage, None)
        return data


def image_bytes(path: str | Path) -> tuple[str, bytes]:
    suffix = Path(path).suffix.lower()
    mime = "image/png" if suffix == ".png" else "image/jpeg"
    return mime, Path(path).read_bytes()
