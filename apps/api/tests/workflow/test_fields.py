from copy import deepcopy

import pytest

from app.workflow.content import normalize_content
from app.workflow.errors import InvalidPatch
from app.workflow.fields import (
    canonical_path, changed_paths, default_update_paths, field_version, is_locked,
    make_snapshot, merge_ai_candidate, unlocked_update_paths, validate_ai_paths,
)


@pytest.fixture
def content():
    return normalize_content({"stem": "x", "parts": []})


def apply(content, base, payload, *, old_meta=None, new_meta=None, paths=("answer", "steps"), **overrides):
    snapshot = make_snapshot(problem_id="p", document_id="d", content_revision=3,
                             field_meta=old_meta, update_paths=paths)
    kwargs = dict(existing=base, payload=payload, content=content, snapshot=snapshot,
                  field_meta=new_meta if new_meta is not None else old_meta,
                  content_revision=3, publication_status="draft", problem_id="p", document_id="d",
                  update_paths=paths)
    kwargs.update(overrides)
    return merge_ai_candidate(**kwargs)


def test_parent_nested_locks_and_versions(content):
    assert canonical_path("parts.a.knowledge.direct") == "parts/a/knowledge.direct"
    meta = {"thinking": {"locked": True, "version": 1}, "parts/a/answer": {"locked": True, "version": 2}}
    assert is_locked(meta, "thinking.method")
    assert is_locked(meta, "parts/a/answer")
    assert not is_locked(meta, "parts/a/steps")
    assert is_locked({"answer": {"locked": True}}, "parts/a/answer")
    assert not is_locked({"parts/a/answer": {"locked": True}}, "parts/b/answer")
    assert field_version(meta, "thinking.breakthrough") == 1
    assert field_version({"thinking.method": {"version": 5}}, "thinking") == 5


def test_locks_added_after_queue_are_read_at_apply(content):
    base = {"answer": "human", "steps": ["old"], "custom": {"keep": 1}}
    result = apply(content, base, {"answer": "AI", "steps": ["AI"]},
                   new_meta={"answer": {"locked": True}})
    assert result.applied == ("steps",)
    assert [(item.path, item.code) for item in result.skipped] == [("answer", "field_locked")]
    assert result.value["answer"] == "human"
    assert result.value["custom"] == {"keep": 1}


def test_unlocked_field_edited_after_queue_is_not_overwritten(content):
    result = apply(content, {"answer": "human", "steps": []}, {"answer": "AI", "steps": ["AI"]},
                   new_meta={"answer": {"version": 7, "source": "manual", "locked": False}})
    assert result.value["answer"] == "human"
    assert result.applied == ("steps",)
    assert [(item.path, item.code) for item in result.conflicts] == [("answer", "field_version_conflict")]


def test_manual_source_alone_is_not_a_whole_problem_lock(content):
    meta = {"answer": {"version": 7, "source": "manual", "locked": False}}
    result = apply(content, {"answer": "human"}, {"answer": "AI"}, old_meta=meta)
    assert result.applied == ("answer",)
    assert result.value["answer"] == "AI"


@pytest.mark.parametrize("override,code", [
    ({"publication_status": "published"}, "document_published"),
    ({"publication_status": "pending"}, "document_published"),
    ({"content_revision": 4}, "content_revision_conflict"),
    ({"problem_id": "other"}, "snapshot_identity_mismatch"),
    ({"deleted": True}, "problem_deleted"),
])
def test_global_conflicts_leave_all_fields_unchanged(content, override, code):
    result = apply(content, {"answer": "human"}, {"answer": "AI"}, **override)
    assert not result.applied
    assert result.value == {"answer": "human"}
    assert {item.code for item in result.conflicts} == {code}


def test_nested_sibling_edit_preserves_only_conflicting_path(content):
    result = apply(content, {"thinking": {"method": "human", "breakthrough": "old"}},
                   {"thinking": {"method": "AI", "breakthrough": "AI"}}, paths=("thinking",),
                   old_meta={"thinking": {"version": 2}},
                   new_meta={"thinking": {"version": 2}, "thinking.method": {"version": 6}})
    assert result.applied == ("thinking.breakthrough",)
    assert [item.path for item in result.conflicts] == ["thinking.method"]
    assert result.value["thinking"]["method"] == "human"


def test_partial_update_does_not_clear_parts_or_unknown_fields(content):
    base = {"answer": "old", "parts": [{"part_id": "a", "answer": "child", "custom": 1}], "custom": 2}
    original = deepcopy(base)
    result = apply(content, base, {"answer": "new", "methods": ["not requested"], "unknown": "no"},
                   paths=("answer",))
    assert base == original
    assert result.value == {**base, "answer": "new"}
    assert [issue.code for issue in result.skipped] == ["outside_update_paths", "unsupported_candidate_field"]


def test_part_patch_uses_id_and_preserves_other_part_fields(content):
    content["parts"] = [{"part_id": "a", "number": "(1)", "stem": "child"}]
    result = apply(content, {"parts": [{"part_id": "a", "answer": "human", "steps": ["keep"]}]},
                   {"parts": [{"number": "1", "answer": "AI", "steps": ["not requested"]}]},
                   paths=("parts/a/answer",))
    assert result.applied == ("parts/a/answer", "answer")
    assert result.value["parts"][0]["steps"] == ["keep"]


def test_no_new_scope_can_be_added_after_snapshot(content):
    snapshot = make_snapshot(problem_id="p", document_id="d", content_revision=3,
                             field_meta={}, update_paths=["steps"])
    result = apply(content, {"answer": "old"}, {"answer": "AI"}, paths=("answer",), snapshot=snapshot)
    assert [item.code for item in result.conflicts] == ["not_in_snapshot"]
    assert not result.applied


def test_all_locked_has_no_update_paths(content):
    paths = default_update_paths(content)
    assert unlocked_update_paths({path: {"locked": True} for path in paths}, paths) == ()
    remaining = unlocked_update_paths({"thinking.method": {"locked": True}}, ["thinking"])
    assert "thinking.method" not in remaining
    assert "thinking.breakthrough" in remaining


@pytest.mark.parametrize("paths", [["content.stem"], ["parts/a/number"], ["parts/missing/answer"], ["*"]])
def test_ai_scope_cannot_change_content_identity_or_unknown_fields(content, paths):
    with pytest.raises(InvalidPatch):
        validate_ai_paths(paths, content)


def test_changed_paths_uses_stable_child_id_not_number(content):
    content["parts"] = [{"part_id": "a", "number": "(1)", "stem": "child"}]
    after = deepcopy(content)
    after["parts"][0]["stem"] = "edited"
    assert changed_paths(content, after, prefix="content.") == ("parts/a/content.stem",)


def test_multipart_root_module_locks_protect_every_child_and_summary():
    content = normalize_content({"stem": "shared", "parts": [
        {"part_id": "a", "number": "1", "stem": "first"},
        {"part_id": "b", "number": "2", "stem": "second"},
    ]})
    base = {"answer": "1 A\n\n2 B", "steps": ["human overview"],
            "knowledge": {"direct": ["human global"]}, "parts": [
                {"part_id": "a", "answer": "A", "steps": ["human A"], "knowledge": {"direct": ["human A tag"]}},
                {"part_id": "b", "answer": "B", "steps": ["human B"], "knowledge": {"direct": ["human B tag"]}},
            ]}
    paths = ("answer", "steps", "knowledge.direct", "parts/a/answer", "parts/b/answer",
             "parts/a/steps", "parts/b/steps", "parts/a/knowledge.direct", "parts/b/knowledge.direct")
    result = apply(content, base, {"answer": "bad raw summary", "steps": ["bad overview"],
                                  "knowledge": {"direct": ["bad global"]}, "parts": [
                                      {"part_id": "a", "answer": "bad A", "steps": ["bad A"], "knowledge": {"direct": ["bad A tag"]}},
                                      {"part_id": "b", "answer": "bad B", "steps": ["bad B"], "knowledge": {"direct": ["bad B tag"]}},
                                  ]}, paths=paths,
                   new_meta={"answer": {"locked": True}, "steps": {"locked": True}, "knowledge.direct": {"locked": True}})
    assert result.value == base
    assert not result.applied


def test_one_part_lock_allows_sibling_but_never_raw_root_bypass():
    from app.workflow.analysis import analysis_tags, reference_from_analysis

    content = normalize_content({"stem": "shared", "parts": [
        {"part_id": "a", "number": "1", "stem": "first"},
        {"part_id": "b", "number": "2", "stem": "second"},
    ]})
    base = {"answer": "1 human A\n\n2 old B", "knowledge": {"direct": ["human A tag", "old B tag"]}, "parts": [
        {"part_id": "a", "answer": "human A", "knowledge": {"direct": ["human A tag"]}},
        {"part_id": "b", "answer": "old B", "knowledge": {"direct": ["old B tag"]}},
    ]}
    result = apply(content, base, {"answer": "1 bad A\n\n2 new B", "knowledge": {"direct": ["bad A tag"]}, "parts": [
        {"part_id": "a", "answer": "bad A", "knowledge": {"direct": ["bad A tag"]}},
        {"part_id": "b", "answer": "new B", "knowledge": {"direct": ["new B tag"]}},
    ]}, paths=("answer", "knowledge.direct", "parts/a/answer", "parts/b/answer", "parts/a/knowledge.direct", "parts/b/knowledge.direct"),
                   new_meta={"parts/a/answer": {"locked": True}, "parts/a/knowledge.direct": {"locked": True}})
    assert result.value["parts"][0]["answer"] == "human A"
    assert result.value["parts"][1]["answer"] == "new B"
    assert result.value["answer"] == reference_from_analysis(result.value, content) == "1 human A\n\n2 new B"
    names = {tag.name for tag in analysis_tags(result.value, content)}
    assert names == {"human A tag", "new B tag"}
    assert "bad A tag" not in names


def test_root_module_edit_after_queue_protects_all_child_representations():
    content = normalize_content({"stem": "x", "parts": [{"part_id": "a", "number": "1", "stem": "a"}]})
    result = apply(content, {"knowledge": {"direct": ["manual"]}, "parts": [{"part_id": "a", "knowledge": {"direct": ["old child"]}}]},
                   {"knowledge": {"direct": ["AI"]}, "parts": [{"part_id": "a", "knowledge": {"direct": ["AI"]}}]},
                   paths=("knowledge.direct", "parts/a/knowledge.direct"),
                   new_meta={"knowledge.direct": {"version": 9, "source": "manual"}})
    assert not result.applied
    assert result.value["knowledge"]["direct"] == ["manual"]
