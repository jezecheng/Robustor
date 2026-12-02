"""Provider identity must be available before an audited HTTP request is sent."""

from app.pipeline.providers import chat, register, vlm


def config():
    return {
        "provider": "vlm", "api_key": "synthetic-test-only", "model": "test-model",
        "base_url": "https://example.invalid", "provider_id": "provider-1",
        "provider_name": "测试配置",
    }


def test_tagger_receives_provider_identity_before_sending(monkeypatch):
    monkeypatch.setattr(register, "effective_ai_config", lambda _session: config())
    monkeypatch.setattr(chat, "ChatProvider", lambda **kwargs: kwargs)
    provider = register.get_chat_provider()
    assert provider["provider_id"] == "provider-1"
    assert provider["provider_name"] == "测试配置"


def test_ocr_receives_provider_identity_before_sending(monkeypatch):
    monkeypatch.setattr(register, "effective_ai_config", lambda _session: config())
    monkeypatch.setattr(vlm, "VlmOcrProvider", lambda **kwargs: kwargs)
    provider = register.get_ocr_provider()
    assert provider["provider_id"] == "provider-1"
    assert provider["provider_name"] == "测试配置"
