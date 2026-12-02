"""Fail closed until the owners' real workflow/runtime implementations exist."""

from __future__ import annotations

from importlib import import_module
from inspect import signature
from types import SimpleNamespace

from .errors import AnswerError


def workflow_api() -> SimpleNamespace:
    try:
        guards = import_module("app.workflow.guards")
        service = import_module("app.workflow.service")
        fields = import_module("app.workflow.fields")
        content = import_module("app.workflow.content")
        return SimpleNamespace(
            ensure_draft=guards.ensure_draft, ensure_problem_draft=guards.ensure_problem_draft,
            get_visible_document=guards.get_visible_document, get_visible_problem=guards.get_visible_problem,
            retained_problem_filter=guards.retained_problem_filter, lock_document=guards.lock_document,
            read_analysis=service.read_analysis, build_ai_snapshot=service.build_ai_snapshot,
            patch_problem_analysis=service.patch_problem_analysis, apply_ai_candidate=service.apply_ai_candidate,
            field_version=fields.field_version,
            normalize_content=content.normalize_content,
        )
    except (ImportError, AttributeError) as exc:
        raise AnswerError(409, "answer_workflow_unavailable", "图片答案等待统一草稿/版本/锁服务接线，未修改答案") from exc


def runtime_api():
    try:
        runtime = import_module("app.tasks.runtime")
        for name in ("create_operation", "enqueue", "start", "stage", "progress", "heartbeat", "finish", "event", "request_context"):
            if not callable(getattr(runtime, name, None)):
                raise AttributeError(name)
        return runtime
    except (ImportError, AttributeError) as exc:
        raise AnswerError(409, "answer_runtime_unavailable", "图片答案等待统一任务运行记录服务接线，未调用模型") from exc


def instrumented_vlm():
    try:
        cls = import_module("app.exam.vlm").ExamVLM
        if not {"run_id", "prompt_version", "audit_store", "transport"}.issubset(signature(cls).parameters):
            raise AttributeError("per-attempt ExamVLM")
        return cls
    except (ImportError, AttributeError, TypeError, ValueError) as exc:
        raise AnswerError(409, "answer_audit_unavailable", "图片答案等待逐 HTTP 尝试审计接线，未调用模型") from exc
