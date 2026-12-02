from dataclasses import replace
from datetime import datetime, timezone

import pytest

from app.answers.candidates import PartBasis, ProblemBasis, normalize_candidates, plan_application
from app.answers.errors import AnswerError
from app.schemas import RecognitionApplyIn, RecognitionOut


def problem(identity="p1", number="1", parts=()):
    versions = {"answer": 1, "steps": 2}
    for part in parts:
        versions.update({f"parts/{part.part_id}/answer": 3, f"parts/{part.part_id}/steps": 4})
    return ProblemBasis(identity, 5, 2, number=number, parts=tuple(parts), answer_field_versions=versions)


def raw(number="1", **fields):
    return {"number": number, "answer_latex": r"\begin{aligned}x&=\frac{1}{2}\\y&=\sqrt{x}\end{aligned}", **fields}


def normalize(rows, problems=None, **kwargs):
    return normalize_candidates({"candidates": rows, "notes": "原图含手写，未纠正"},
                                evidence_ids=["e1", "e2"], problems=problems or [problem()], **kwargs)[0]


def application(candidate, **fields):
    return RecognitionApplyIn.model_validate({"items": [{"candidate_id": candidate["candidate_id"], "problem_id": "p1",
                                                         "expected_revision": 5, **fields}]})


def test_printed_handwritten_latex_and_steps_preserved_not_solved():
    visible = raw(answer_text="这是原图中的错误，保留", steps=[{"content": r"x=\frac{1}{0}", "reason": ""}], confidence=None)
    candidate = normalize([visible])[0]
    assert candidate["answer_latex"] == visible["answer_latex"]
    assert candidate["steps"] == visible["steps"]
    assert candidate["confidence"] is None and candidate["match_status"] == "matched"
    assert candidate["problem_id"] == "p1" and candidate["evidence_id"] is None


def test_single_image_is_known_source_without_array_identity_guess():
    candidates, _ = normalize_candidates({"candidates": [raw()]}, evidence_ids=["e1"], problems=[problem()])
    assert candidates[0]["evidence_id"] == "e1"


def test_cross_page_candidate_lists_sources_without_positional_matching():
    candidate = normalize([raw(evidence_ids=["e2", "e1", "e2"])])[0]
    assert candidate["evidence_ids"] == ["e2", "e1"] and candidate["evidence_id"] is None


def test_model_supplied_stable_ids_and_candidate_ids_not_trusted():
    candidate = normalize([raw(problem_id="wrong", part_id="wrong", candidate_id="model-id")])[0]
    assert candidate["problem_id"] == "p1" and candidate["part_id"] is None
    assert candidate["candidate_id"] != "model-id"


@pytest.mark.parametrize("rows,code", [
    ([raw(evidence_ids=["outside"])], "unknown_ocr_evidence"),
    ([raw(confidence=True)], "invalid_ocr_confidence"),
    ([raw(confidence=float("nan"))], "invalid_ocr_confidence"),
    ([raw(confidence=1.01)], "invalid_ocr_confidence"),
    ([raw(answer_latex=None)], "invalid_ocr_candidate"),
    ([raw(steps=None)], "invalid_ocr_steps"),
    ([raw(steps=[{"content": "x", "step": True}])], "invalid_ocr_steps"),
    (["not-a-candidate"], "invalid_ocr_candidate"),
])
def test_invalid_model_payloads_have_domain_errors(rows, code):
    with pytest.raises(AnswerError) as caught:
        normalize(rows)
    assert caught.value.code == code


def test_true_zero_confidence_preserved():
    assert normalize([raw(confidence=0)])[0]["confidence"] == 0


def test_empty_ocr_result_is_not_a_generated_solution():
    assert normalize([]) == []


def test_duplicate_exam_number_needs_teacher_even_with_section_hint():
    p1, p2 = replace(problem(), section="选择题"), replace(problem("p2"), section="填空题")
    candidate = normalize([raw(section="选择题")], [p1, p2])[0]
    assert candidate["match_status"] == "ambiguous" and candidate["problem_id"] is None
    assert {choice["problem_id"] for choice in candidate["binding_options"]} == {"p1", "p2"}


def test_missing_and_unknown_number_never_use_array_order():
    rows = normalize([raw(""), raw("7")], [problem("p2", "2"), problem()])
    assert all(candidate["problem_id"] is None and candidate["match_status"] == "unmatched" for candidate in rows)


def test_explicit_single_target_without_visible_number_is_not_a_guess():
    candidate = normalize([raw("")], target_problem_id="p1")[0]
    assert candidate["problem_id"] == "p1" and candidate["match_status"] == "matched"
    contradictory = normalize([raw("99")], target_problem_id="p1")[0]
    assert contradictory["problem_id"] is None and contradictory["binding_issue"] == "printed_number_mismatch"


def test_multiple_fragments_same_target_do_not_last_write_or_concatenate():
    candidates = normalize([raw(evidence_ids=["e1"]), raw(evidence_ids=["e2"])])
    assert all(candidate["match_status"] == "ambiguous" and candidate["problem_id"] is None for candidate in candidates)


def test_parts_match_unique_number_not_part_array_index():
    p = problem(parts=[PartBasis("part-b", "2"), PartBasis("part-a", "1")])
    candidate = normalize([raw(part_number="（１）")], [p])[0]
    assert candidate["part_id"] == "part-a"
    missing = normalize([raw()], [p])[0]
    assert missing["match_status"] == "ambiguous" and missing["part_id"] is None


def test_duplicate_part_number_requires_binding():
    p = problem(parts=[PartBasis("part-a", "1"), PartBasis("part-b", "1")])
    candidate = normalize([raw(part_number="1")], [p])[0]
    assert candidate["match_status"] == "ambiguous" and candidate["part_id"] is None


def test_explicit_part_target_with_unreadable_numbers():
    p = problem(parts=[PartBasis("part-a", "1"), PartBasis("part-b", "2")])
    candidate = normalize([raw("")], [p], target_problem_id="p1", target_part_id="part-b")[0]
    assert candidate["part_id"] == "part-b"


def test_application_omits_empty_steps_and_unrecognized_analysis_fields():
    p = problem()
    candidate = normalize([raw(steps=[], thinking="invented", knowledge={"direct": ["invented"]})])[0]
    plan = plan_application([candidate], application(candidate), saved_problems=[p], current_problems=[p])[0]
    assert plan.payload == {"answer": candidate["answer_latex"]}
    assert plan.update_paths == ("answer",)


def test_teacher_can_explicitly_bind_ambiguous_candidate_within_original_scope():
    p1, p2 = problem(), problem("p2")
    candidate = normalize([raw()], [p1, p2])[0]
    assert candidate["match_status"] == "ambiguous"
    plan = plan_application([candidate], application(candidate), saved_problems=[p1, p2], current_problems=[p1, p2])[0]
    assert plan.problem_id == "p1"


def test_part_application_groups_patches_by_stable_id_without_rebuilding_parts():
    p = problem(parts=[PartBasis("part-b", "2"), PartBasis("part-a", "1")])
    candidates = normalize([raw(part_number="1"), raw(part_number="2", steps=[r"x=\frac12"])], [p])
    request = RecognitionApplyIn.model_validate({"items": [
        {"candidate_id": candidates[0]["candidate_id"], "problem_id": "p1", "part_id": "part-a", "expected_revision": 5},
        {"candidate_id": candidates[1]["candidate_id"], "problem_id": "p1", "part_id": "part-b", "expected_revision": 5},
    ]})
    plan = plan_application(candidates, request, saved_problems=[p], current_problems=[p])[0]
    assert "answer" not in plan.payload
    assert [part["part_id"] for part in plan.payload["parts"]] == ["part-a", "part-b"]
    assert "steps" not in plan.payload["parts"][0]
    assert plan.update_paths == ("parts/part-a/answer", "parts/part-b/answer", "parts/part-b/steps")


@pytest.mark.parametrize("change,code", [
    ({"revision": 6}, "revision_conflict"),
    ({"content_revision": 3}, "answer_candidate_stale"),
    ({"answer_field_versions": {"answer": 2, "steps": 2}}, "answer_candidate_stale"),
    ({"answer_field_versions": {}}, "answer_candidate_stale"),
])
def test_application_content_revision_and_field_versions(change, code):
    p = problem()
    candidate = normalize([raw()])[0]
    with pytest.raises(AnswerError) as caught:
        plan_application([candidate], application(candidate), saved_problems=[p], current_problems=[replace(p, **change)])
    assert caught.value.code == code


def test_unrelated_steps_edit_does_not_conflict_with_answer_only_candidate():
    p = problem()
    candidate = normalize([raw()])[0]
    current = replace(p, revision=6, answer_field_versions={"answer": 1, "steps": 99})
    plan = plan_application([candidate], application(candidate, expected_revision=6), saved_problems=[p], current_problems=[current])[0]
    assert plan.update_paths == ("answer",)


def test_rejected_applied_stale_and_out_of_scope_bindings_blocked():
    p = problem()
    candidate = normalize([raw()])[0]
    for status in ("applied", "rejected", "stale"):
        with pytest.raises(AnswerError) as caught:
            plan_application([{**candidate, "match_status": status}], application(candidate), saved_problems=[p], current_problems=[p])
        assert caught.value.code == "answer_candidate_not_applicable"
    with pytest.raises(AnswerError) as caught:
        plan_application([candidate], application(candidate, problem_id="outside"), saved_problems=[p], current_problems=[p])
    assert caught.value.code == "answer_binding_out_of_scope"


def test_multipart_root_and_duplicate_bindings_are_not_overwrites():
    p = problem(parts=[PartBasis("part-a", "1")])
    candidate = normalize([raw()], [p])[0]
    with pytest.raises(AnswerError) as caught:
        plan_application([candidate], application(candidate), saved_problems=[p], current_problems=[p])
    assert caught.value.code == "answer_part_binding_required"
    p = problem()
    candidate = normalize([raw()])[0]
    request = application(candidate)
    request.items.append(request.items[0])
    with pytest.raises(AnswerError) as caught:
        plan_application([candidate], request, saved_problems=[p], current_problems=[p])
    assert caught.value.code == "duplicate_answer_binding"


def test_actual_m0_serializes_utc_z_snake_case_and_unknown_confidence():
    candidate = normalize([raw()])[0]
    dto = RecognitionOut(id="rec", status="succeeded", created_at=datetime(2026, 12, 2), candidates=[candidate],
                         evidence=[{"id": "e1", "created_at": datetime(2026, 12, 2, tzinfo=timezone.utc)}])
    output = dto.model_dump(mode="json")
    assert output["created_at"] == "2026-12-02T00:00:00Z"
    assert output["evidence"][0]["created_at"].endswith("Z")
    assert output["candidates"][0]["confidence"] is None
    assert "candidate_id" in output["candidates"][0] and "candidateId" not in output["candidates"][0]
