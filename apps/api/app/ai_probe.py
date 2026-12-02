"""AI 配置可用性测试：用一张小尺寸样图走一次真实视觉请求。

只验证「Base URL / Key / 模型」能否通、是否接受图片输入，不回传 Key。
每次测试也会记入 AI 用量日志（业务场景=连接测试），方便在「AI 用量」页核对
配置是否工作、一次测试消耗多少 token。
"""

from __future__ import annotations

import base64
import io
import time

import httpx
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy.orm import Session

from .pipeline.providers.chat import chat_endpoint
from .observability.attempts import AttemptMeta, AttemptStore, SessionAttemptStore, send_http
from .observability.context import TraceContext, current_context, new_call_id
from .observability.debug import DebugStore
from .observability.redaction import redact_text
from .observability.session import independent_factory

TIMEOUT = 25.0
PROMPT = "图中写的是什么数字？只回复数字本身。"


def _sample_image() -> str:
    image = Image.new("RGB", (128, 64), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.load_default(size=44)
    except TypeError:  # 老版本 Pillow 没有 size 参数
        font = ImageFont.load_default()
    draw.text((10, 6), "42", fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def probe(
    base_url: str,
    model: str,
    api_key: str,
    *,
    session: Session | None = None,
    provider_name: str = "",
    provider_id: str | None = None,
    operation_id: str | None = None,
    audit_store: AttemptStore | None = None,
    debug_store: DebugStore | None = None,
    transport=None,
) -> dict:
    started = time.perf_counter()
    attempt = None

    def finish(
        result: dict, *, success: bool, usage: dict | None = None, error: str | None = None
    ) -> dict:
        if attempt is not None:
            attempt.mark_business("succeeded" if success else "failed", error=error)
        return result

    payload = {
        "model": model,
        "temperature": 0,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{_sample_image()}"},
                    },
                ],
            }
        ],
    }
    headers = {"Authorization": f"Bearer {api_key}"}

    try:
        factory = independent_factory(session) if audit_store is None else None
        context = current_context()
        if operation_id:
            from dataclasses import replace

            context = replace(context, operation_id=operation_id)
        response, attempt = send_http(
            chat_endpoint(base_url), payload=payload, headers=headers, timeout=TIMEOUT,
            meta=AttemptMeta("连接测试", provider_name or "连接测试", model, provider_id, context=context),
            call_id=new_call_id(), attempt_no=1, post=transport or httpx.post,
            store=audit_store or SessionAttemptStore(factory), debug_store=debug_store,
        )
    except Exception as exc:  # noqa: BLE001 - 网络/超时统一转成可读信息
        attempt = attempt or getattr(exc, "robustor_attempt", None)
        message = redact_text(f"连接失败：{type(exc).__name__}: {exc}", secrets=(api_key,))[:300]
        return finish(
            {"ok": False, "latency_ms": int((time.perf_counter() - started) * 1000), "message": message},
            success=False,
            error=message,
        )

    latency_ms = int((time.perf_counter() - started) * 1000)
    if response.status_code >= 400:
        message = redact_text(f"HTTP {response.status_code}: {response.text}", secrets=(api_key,))[:300]
        return finish(
            {"ok": False, "latency_ms": latency_ms, "message": message},
            success=False,
            error=message,
        )

    try:
        body = attempt.json_body()
        usage = body.get("usage")
        content = body["choices"][0]["message"]["content"]
    except Exception as exc:  # noqa: BLE001
        if attempt.fields.get("business_status") != "failed":
            attempt.mark_parse(False, error=f"{type(exc).__name__}: {exc}")
        message = "响应不是 OpenAI Chat Completions 格式"
        return finish(
            {"ok": False, "latency_ms": latency_ms, "message": message},
            success=False,
            error=message,
        )

    text = str(content or "").strip()
    attempt.mark_parse(True)
    if not text:
        message = "模型返回了空内容"
        return finish(
            {"ok": False, "latency_ms": latency_ms, "message": message},
            success=False,
            usage=usage,
            error=message,
        )
    return finish(
        {"ok": True, "latency_ms": latency_ms, "message": f"模型已响应：{redact_text(text, secrets=(api_key,))[:60]}"},
        success=True,
        usage=usage,
    )
