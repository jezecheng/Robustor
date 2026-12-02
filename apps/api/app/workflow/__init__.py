"""Teacher workflow contracts; importing pure helpers never opens the database."""

from .analysis import patch_analysis, reference_from_analysis
from .content import flatten_content, normalize_content, patch_content
from .fields import AiSnapshot, CandidateMerge, field_version, merge_ai_candidate


def __getattr__(name: str):
    if name in {"apply_ai_candidate", "sync_derived", "build_ai_snapshot"}:
        from . import service
        return getattr(service, name)
    if name in {"ensure_draft", "ensure_problem_draft", "lock_document", "get_visible_problem"}:
        from . import guards
        return getattr(guards, name)
    if name in {"prepare_generation", "preflight_ai_attempt"}:
        from . import generation
        return getattr(generation, name)
    raise AttributeError(name)


__all__ = [
    "AiSnapshot", "CandidateMerge", "apply_ai_candidate", "build_ai_snapshot", "ensure_draft",
    "ensure_problem_draft", "field_version", "flatten_content", "get_visible_problem", "lock_document",
    "merge_ai_candidate", "normalize_content", "patch_analysis", "patch_content",
    "prepare_generation", "preflight_ai_attempt", "reference_from_analysis", "sync_derived",
]
