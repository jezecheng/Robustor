from copy import deepcopy

import pytest

from app.ingest.structure import flatten_problem
from app.workflow.content import flatten_content, normalize_content, patch_content
from app.workflow.errors import InvalidPatch


def test_flatten_preserves_english_prompt_input_exactly():
    raw = {"letter": "A", "title": "The True Value of Work",
           "stem": "Shared passage with blanks 21–22.\nWords: A. grow B. work",
           "sub_questions": [{"number": "21", "stem": "Choose the correct word.",
                              "options": ["A. equal", "B. equals", "C. equalled"]}]}
    content = normalize_content(raw, id_factory=lambda: "part-one")
    assert flatten_content(content) == flatten_problem(raw)
    assert "part-one" not in flatten_content(content)
    assert normalize_content(content) == content


@pytest.mark.parametrize("stem", ["A standalone question.", r"求 $\frac{x^2}{2}$，单位 m/s。"])
def test_plain_and_latex_stems_are_unchanged(stem):
    assert flatten_content(normalize_content({"stem": stem})) == stem


def test_content_patch_keeps_unknown_fields_and_other_children():
    content = normalize_content({"stem": "passage", "evidence": {"page": 3}, "parts": [
        {"part_id": "a", "number": "1", "stem": "first", "unknown": {"keep": 1}},
        {"part_id": "b", "number": "1", "stem": "second", "options": ["A. old"]},
    ]})
    original = deepcopy(content)
    updated = patch_content(content, {"parts": [{"part_id": "a", "number": "99", "stem": "edited"}]})
    assert content == original
    assert updated["parts"][0]["part_id"] == "a"
    assert updated["parts"][0]["unknown"] == {"keep": 1}
    assert updated["parts"][1] == content["parts"][1]
    assert updated["evidence"] == {"page": 3}
    assert patch_content(updated, {"parts": []}) == updated


def test_add_remove_children_is_explicit_and_stable():
    base = normalize_content({"stem": "x", "parts": [{"part_id": "a", "stem": "first"}]})
    updated = patch_content(base, {"parts": [{"stem": "second"}]}, id_factory=lambda: "b")
    assert [part["part_id"] for part in updated["parts"]] == ["a", "b"]
    removed = patch_content(updated, {"parts": [{"part_id": "a", "_delete": True}]})
    assert [part["part_id"] for part in removed["parts"]] == ["b"]


@pytest.mark.parametrize("patch,code", [
    ({"source_key": "other"}, "immutable_identity"),
    ({"status": "confirmed"}, "immutable_identity"),
    ({"publication_status": "published"}, "immutable_identity"),
    ({"parts": [{"part_id": "unknown", "stem": "x"}]}, "part_not_found"),
    ({"parts": [{"number": "1", "_delete": True}]}, "part_id_required"),
    ({"parts": [{"part_id": "../bad", "stem": "x"}]}, "invalid_part_id"),
    ({"parts": [{"part_id": "a", "stem": "x"}, {"part_id": "a", "stem": "y"}]}, "duplicate_part_id"),
])
def test_content_identity_and_ambiguous_patch_rejected(patch, code):
    base = normalize_content({"stem": "x", "parts": [{"part_id": "a", "number": "1", "stem": "a"}]})
    with pytest.raises(InvalidPatch) as exc:
        patch_content(base, patch)
    assert exc.value.code == code
