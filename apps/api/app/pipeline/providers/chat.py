"""打标用的 chat provider（OpenAI 兼容 /chat/completions）。

只有设置页存在「使用中」且能解出 Key 的配置时，`register.get_chat_provider` 才会实例化；
任何网络或解析异常统一抛 RuntimeError，由打标阶段降级回本地词表匹配，保证批量导入
不会因为模型故障中断。
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable

import httpx

from ...observability.attempts import AttemptMeta, AttemptStore, send_http
from ...observability.context import new_call_id, tracked_attempt
from ...observability.debug import DebugStore
from ...observability.redaction import redact_text

TIMEOUT = 60.0

UsageHook = Callable[[dict], None]


def chat_endpoint(base_url: str) -> str:
    """兼容两种配置写法：完整端点，或只写到 /v1 的 Base URL。"""
    url = (base_url or "").strip().rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    return f"{url}/chat/completions"


def parse_json_object(content: str) -> dict:
    """从模型输出里抠出第一个 JSON 对象（允许 markdown 代码围栏）。"""
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[A-Za-z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object in chat response")
    return json.loads(text[start : end + 1])


class ChatProvider:
    name = "chat"

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        timeout: float = TIMEOUT,
        on_usage: UsageHook | None = None,
        *,
        provider_id: str | None = None,
        provider_name: str = "chat",
        scene: str = "知识点打标",
        audit_store: AttemptStore | None = None,
        debug_store: DebugStore | None = None,
        transport: Callable | None = None,
    ) -> None:
        if not api_key:
            raise RuntimeError("chat provider requires api key")
        self.api_key = api_key
        self.base_url = base_url
        self.model = model
        self.timeout = timeout
        self.on_usage = on_usage
        self.provider_id = provider_id
        self.provider_name = provider_name
        self.scene = scene
        self.audit_store = audit_store
        self.debug_store = debug_store
        self.transport = transport

    def complete_json(self, system: str, user: str) -> dict:
        payload = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        started = time.perf_counter()
        usage: dict | None = None
        attempt = None
        try:
            response, attempt = send_http(
                chat_endpoint(self.base_url), payload=payload, headers=headers, timeout=self.timeout,
                meta=AttemptMeta(self.scene, self.provider_name, self.model, self.provider_id),
                call_id=new_call_id(), attempt_no=1, post=self.transport or httpx.post,
                store=self.audit_store, debug_store=self.debug_store,
            )
            response.raise_for_status()
            body = attempt.json_body()
            usage = body.get("usage")
            content = body["choices"][0]["message"]["content"]
            data = parse_json_object(content)
        except Exception as exc:
            attempt = attempt or getattr(exc, "robustor_attempt", None)
            safe_error = redact_text(f"{type(exc).__name__}: {exc}", secrets=(self.api_key,))
            if attempt is not None:
                if attempt.fields.get("http_status") and 200 <= attempt.fields["http_status"] < 300 and attempt.fields.get("business_status") != "failed":
                    attempt.mark_parse(False, error=safe_error)
                self._report(usage, False, started, safe_error, attempt)
            raise RuntimeError(f"chat completion failed: {safe_error}") from None
        attempt.mark_parse(True)
        self._report(usage, True, started, None, attempt)
        return data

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
