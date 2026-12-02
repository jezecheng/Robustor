"""试卷结构化专用的多模态调用封装。"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.orm import Session

from ..ai_config import effective
from ..pipeline.providers.chat import chat_endpoint, parse_json_object
from ..observability.attempts import (
    AttemptMeta, AttemptStore, SessionAttemptStore, response_attempt, send_http,
)
from ..observability.context import current_context, new_call_id
from ..observability.debug import DebugStore
from ..observability.redaction import redact_text
from ..observability.session import independent_factory

PAGE_TIMEOUT = 300.0
SOLUTION_TIMEOUT = 180.0

# 长任务里偶发的连接中断 / 限流 / 网关错误，重试即可恢复。
RETRY_DELAYS = (2.0, 6.0)

_VALID_ESCAPES = {'"', "\\"}


@dataclass
class VLMResult:
    """VLM 调用结果，包含解析后的 JSON 和 token 用量。"""

    payload: dict
    token_input: int = 0
    token_output: int = 0
    request_id: str | None = None
    call_id: str | None = None
    usage_known: bool = False
    audit_incomplete: bool = False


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
        job_id: str | None = None,
        document_id: str | None = None,
        operation_id: str | None = None,
        problem_id: str | None = None,
        job_run_id: str | None = None,
        run_id: str | None = None,
        audit_store: AttemptStore | None = None,
        debug_store: DebugStore | None = None,
        transport: Any = None,
        prompt_version: str | None = None,
        config: dict[str, Any] | None = None,
    ) -> None:
        cfg = config if config is not None else effective(config_session)
        if not cfg.get("api_key"):
            raise RuntimeError("未配置可用的 AI Key，请先在设置页配置视觉模型")
        self.base_url = cfg["base_url"]
        self.model = cfg["model"]
        self.api_key = cfg["api_key"]
        self.provider_name = cfg.get("provider_name") or "未命名配置"
        self.provider_id = cfg.get("provider_id")
        self.usage_session = usage_session
        self.job_id = job_id
        self.document_id = document_id
        self.operation_id = operation_id
        self.problem_id = problem_id
        self.run_id = run_id or job_run_id
        self.audit_store = audit_store or SessionAttemptStore(independent_factory(usage_session or config_session))
        self.debug_store = debug_store
        self.transport = transport
        self.prompt_version = prompt_version

    def _meta(self, scene: str) -> AttemptMeta:
        context = current_context()
        values = {key: value for key, value in {
            "job_id": self.job_id, "document_id": self.document_id,
            "operation_id": self.operation_id, "problem_id": self.problem_id,
            "run_id": self.run_id,
        }.items() if value is not None}
        return AttemptMeta(scene, self.provider_name, self.model, self.provider_id,
                           context=replace(context, **values), prompt_version=self.prompt_version)

    def complete_json(
        self,
        system: str,
        user: str,
        *,
        scene: str,
        images: list[tuple[str, bytes]] | None = None,
        timeout: float = PAGE_TIMEOUT,
    ) -> dict[str, Any]:
        return self.complete_json_with_usage(system, user, scene=scene, images=images, timeout=timeout).payload

    def complete_json_with_usage(
        self,
        system: str,
        user: str,
        *,
        scene: str,
        images: list[tuple[str, bytes]] | None = None,
        timeout: float = PAGE_TIMEOUT,
    ) -> VLMResult:
        """与 complete_json 相同，但返回包含 token 用量的 VLMResult。"""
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
        call_id = new_call_id()
        attempt = None
        try:
            response = self._post(payload, timeout, scene=scene, call_id=call_id)
            attempt = response_attempt(response)
            body = attempt.json_body() if attempt else response.json()
            text = body["choices"][0]["message"]["content"]
            data = _parse_lenient(text)
        except Exception as exc:  # noqa: BLE001 - 统一转成业务错误
            safe_error = redact_text(f"{type(exc).__name__}: {exc}", secrets=(self.api_key,))
            if attempt is not None and attempt.fields.get("business_status") != "failed":
                attempt.mark_parse(False, error=safe_error)
            raise RuntimeError(f"AI 调用失败（{scene}）：{safe_error}") from None
        if attempt is not None:
            attempt.mark_parse(True)
            return VLMResult(payload=data, token_input=int(attempt.fields.get("prompt_tokens") or 0),
                             token_output=int(attempt.fields.get("completion_tokens") or 0),
                             request_id=attempt.request_id, call_id=call_id,
                             usage_known=bool(attempt.fields["usage_known"]), audit_incomplete=attempt.audit_incomplete)
        return VLMResult(payload=data, call_id=call_id)

    def _post(self, payload: dict[str, Any], timeout: float, *, scene: str = "exam",
              call_id: str | None = None) -> httpx.Response:
        """发送请求；连接中断、超时、429/5xx 自动重试，其余错误直接抛出。"""
        url = chat_endpoint(self.base_url)
        headers = {"Authorization": f"Bearer {self.api_key}"}
        logical_call = call_id or new_call_id()
        last_exc: Exception | None = None
        for attempt_no, delay in enumerate((0.0, *RETRY_DELAYS), start=1):
            if delay:
                time.sleep(delay)
            try:
                response, attempt = send_http(
                    url, payload=payload, headers=headers, timeout=timeout,
                    meta=self._meta(scene), call_id=logical_call, attempt_no=attempt_no,
                    post=self.transport or httpx.post, store=self.audit_store, debug_store=self.debug_store,
                )
                response.raise_for_status()
                return response
            except httpx.HTTPStatusError as exc:
                if response_attempt(exc.response) is not None:
                    exc.robustor_attempt = response_attempt(exc.response)
                code = exc.response.status_code
                if code < 500 and code != 429:
                    raise
                last_exc = exc
            except httpx.TransportError as exc:
                last_exc = exc
        assert last_exc is not None
        raise last_exc


def image_bytes(path: str | Path) -> tuple[str, bytes]:
    suffix = Path(path).suffix.lower()
    mime = "image/png" if suffix == ".png" else "image/jpeg"
    return mime, Path(path).read_bytes()
