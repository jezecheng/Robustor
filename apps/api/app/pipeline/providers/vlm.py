"""VLM OCR provider（默认不启用）：只有 OCR_PROVIDER=vlm 且 VLM_API_KEY 存在时由 register 实例化。

配置优先取数据库 ai_config（页面可改、保存即刻生效），未配置再回落环境变量：
- VLM_BASE_URL：完整 chat/completions 端点，缺省 https://api.openai.com/v1/chat/completions
- VLM_API_KEY：Bearer token
- VLM_MODEL：默认 gpt-4o-mini
任何网络/解析异常统一抛 RuntimeError，交由上层兜底。
"""

from __future__ import annotations

import base64
import json
import os
import re
import time

import httpx

from ...observability.attempts import AttemptMeta, AttemptStore, send_http
from ...observability.context import new_call_id, tracked_attempt
from ...observability.debug import DebugStore
from ...observability.redaction import redact_text

from ...ai_config import DEFAULT_BASE_URL, DEFAULT_MODEL
from .chat import UsageHook, chat_endpoint

TIMEOUT = 20.0

SYSTEM_PROMPT = (
    "You are an OCR engine for math homework photos. Read the cropped region and "
    "return strict JSON only, no markdown fences."
)

HINT_TEXT = {
    "stem": "printed problem statement",
    "answer": "student's handwritten solution",
    "correction": "teacher or student correction",
    "mark": "teacher's grading symbol (tick, cross, score or plus/minus)",
}


def _user_prompt(hint: str) -> str:
    kind = HINT_TEXT.get(hint, hint)
    return (
        f"Region type: {kind}.\n"
        "Transcribe its content into LaTeX (plain text is fine when it is not math).\n"
        'Respond with JSON: {"latex": "...", "confidence": 0.0} '
        "where confidence is your certainty between 0 and 1."
    )


def _parse_json(content: str) -> dict:
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[A-Za-z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object in VLM response")
    return json.loads(text[start : end + 1])


class VlmOcrProvider:
    name = "vlm"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        on_usage: UsageHook | None = None,
        *,
        provider_id: str | None = None,
        provider_name: str = "vlm",
        scene: str = "OCR 识别",
        audit_store: AttemptStore | None = None,
        debug_store: DebugStore | None = None,
        transport=None,
    ) -> None:
        self.api_key = api_key or os.environ.get("VLM_API_KEY", "")
        if not self.api_key:
            raise RuntimeError("VLM_API_KEY is not set")
        self.base_url = base_url or os.environ.get("VLM_BASE_URL") or DEFAULT_BASE_URL
        self.model = model or os.environ.get("VLM_MODEL") or DEFAULT_MODEL
        self.on_usage = on_usage
        self.provider_id = provider_id
        self.provider_name = provider_name
        self.scene = scene
        self.audit_store = audit_store
        self.debug_store = debug_store
        self.transport = transport

    def recognize(self, image_bytes: bytes, hint: str) -> tuple[str, float]:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        payload = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": _user_prompt(hint)},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                        },
                    ],
                },
            ],
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        started = time.perf_counter()
        usage: dict | None = None
        attempt = None
        try:
            response, attempt = send_http(
                chat_endpoint(self.base_url), payload=payload, headers=headers, timeout=TIMEOUT,
                meta=AttemptMeta(self.scene, self.provider_name, self.model, self.provider_id),
                call_id=new_call_id(), attempt_no=1, post=self.transport or httpx.post,
                store=self.audit_store, debug_store=self.debug_store,
            )
            response.raise_for_status()
            body = attempt.json_body()
            usage = body.get("usage")
            content = body["choices"][0]["message"]["content"]
            data = _parse_json(content)
            latex = str(data.get("latex", ""))
            confidence = float(data.get("confidence", 0.0))
        except Exception as exc:  # noqa: BLE001 - 统一转 RuntimeError 由上层兜底
            attempt = attempt or getattr(exc, "robustor_attempt", None)
            safe_error = redact_text(f"{type(exc).__name__}: {exc}", secrets=(self.api_key,))
            if attempt is not None:
                if attempt.fields.get("http_status") and 200 <= attempt.fields["http_status"] < 300 and attempt.fields.get("business_status") != "failed":
                    attempt.mark_parse(False, error=safe_error)
                self._report(usage, False, started, safe_error, attempt)
            raise RuntimeError(f"vlm ocr failed: {safe_error}") from None
        attempt.mark_parse(True)
        self._report(usage, True, started, None, attempt)
        return latex, round(min(1.0, max(0.0, confidence)), 3)

    def _report(
        self, usage: dict | None, success: bool, started: float, error: str | None, attempt=None
    ) -> None:
        if self.on_usage is None:
            return
        try:
            with tracked_attempt(attempt):
                self.on_usage(
                    {"success": success, "error": error,
                     "latency_ms": int((time.perf_counter() - started) * 1000), "usage": usage}
                )
        except Exception:  # noqa: BLE001 - 用量钩子不能影响主流程
            pass
