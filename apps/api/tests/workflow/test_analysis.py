from copy import deepcopy

import pytest

from app.workflow.analysis import (
    adapt_analysis_candidate, analysis_tags, missing_answer_paths, patch_analysis, reference_from_analysis,
)
from app.workflow.content import normalize_content
from app.workflow.errors import InvalidPatch


@pytest.fixture
def content():
    return normalize_content({"stem": "passage", "parts": [
        {"part_id": "a", "number": "(1)", "stem": "first"},
        {"part_id": "b", "number": "(2)", "stem": "second"},
    ]})


def test_analysis_patch_preserves_children_nested_and_unknown_keys(content):
    base = {"answer": "old summary", "thinking": {"method": "old", "breakthrough": "keep"},
            "knowledge": {"direct": ["old"], "prerequisites": ["keep"]}, "custom": {"keep": 1},
            "parts": [{"part_id": "a", "number": "(1)", "answer": "A", "custom": 2},
                      {"part_id": "b", "number": "(2)", "answer": "B", "steps": ["keep"]}]}
    original = deepcopy(base)
    updated = patch_analysis(base, {"thinking": {"method": "new"}, "knowledge": {"direct": ["new"]},
                                   "parts": [{"part_id": "a", "answer": "edited"}]}, content)
    assert base == original
    assert updated["thinking"] == {"method": "new", "breakthrough": "keep"}
    assert updated["knowledge"] == {"direct": ["new"], "prerequisites": ["keep"]}
    assert updated["custom"] == base["custom"]
    assert updated["parts"][0]["custom"] == 2
    assert updated["parts"][1] == base["parts"][1]
    assert reference_from_analysis(updated, content) == "(1) edited\n\n(2) B"
    assert patch_analysis(updated, {}, content) == updated
    assert patch_analysis(updated, {"parts": []}, content) == updated


def test_ai_part_binding_uses_unique_number_not_array_order(content):
    adapted, issues = adapt_analysis_candidate({"parts": [
        {"number": "2", "answer": "B"}, {"number": "（1）", "answer": "A"},
    ]}, content)
    assert not issues
    assert [p["part_id"] for p in adapted["parts"]] == ["b", "a"]


def test_ambiguous_and_unknown_parts_remain_review_candidates(content):
    content["parts"][1]["number"] = "(1)"
    adapted, issues = adapt_analysis_candidate({"answer": "summary", "parts": [
        {"number": "1", "answer": "ambiguous"}, {"part_id": "missing", "number": "1", "answer": "bad"},
    ]}, content)
    assert adapted == {"answer": "summary", "parts": []}
    assert [issue.code for issue in issues] == ["ambiguous_part_number", "part_not_found"]


def test_duplicate_candidates_do_not_overwrite_same_child(content):
    adapted, issues = adapt_analysis_candidate({"parts": [
        {"part_id": "a", "answer": "first"}, {"number": "1", "answer": "second"},
    ]}, content)
    assert not adapted["parts"]
    assert [issue.code for issue in issues] == ["duplicate_part_candidate"] * 2


def test_analysis_manual_parts_require_stable_id(content):
    with pytest.raises(InvalidPatch) as exc:
        patch_analysis({}, {"parts": [{"number": "1", "answer": "A"}]}, content)
    assert exc.value.code == "invalid_part_id"


def test_readiness_requires_each_retained_child_answer(content):
    assert missing_answer_paths({"answer": "complete looking summary"}, content) == [
        "parts/a/answer", "parts/b/answer"]
    assert missing_answer_paths({"parts": [{"part_id": "a", "answer": "0"},
                                          {"part_id": "b", "answer": "B"}]}, content) == []
    assert missing_answer_paths({"answer": "0"}, {"stem": "x", "parts": []}) == []


def test_tags_derive_from_root_and_known_children_only(content):
    tags = analysis_tags({"knowledge": {"direct": ["root"], "prerequisites": ["prereq"]},
                          "methods": ["method"], "parts": [
                              {"part_id": "a", "knowledge": {"direct": ["part"], "prerequisites": []}},
                              {"part_id": "deleted", "methods": ["must not attach"]},
                          ]}, content)
    assert [(tag.name, tag.weight) for tag in tags] == [
        ("root", 1.0), ("prereq", 0.6), ("method", 1.0), ("part", 0.8)]
