from copy import deepcopy
from datetime import datetime

import pytest

from app.answers.errors import AnswerError
from app.answers.verification import CATEGORIES, normalize_opinions, verification_is_stale, versions_snapshot
from app.schemas import VerificationOut


def report(outcome="pass", *, identity="p1", part_id=None):
    return {"opinions": [{"code": category, "outcome": outcome, "severity": "info", "problem_id": identity,
                          "part_id": part_id, "detail": "具体复核依据", "confidence": 1} for category in CATEGORIES],
            "summary": "独立意见，不替换答案"}


@pytest.mark.parametrize("outcome,status,severity", [("pass", "passed", "info"), ("warning", "warning", "warning"),
                                                   ("unknown", "warning", "warning"), ("fail", "failed", "error")])
def test_explicit_complete_opinions_decide_status_not_confidence(outcome, status, severity):
    opinions, summary, result = normalize_opinions(report(outcome), targets=[("p1", None)])
    assert result == status and all(opinion["severity"] == severity for opinion in opinions)
    assert all("confidence" not in opinion for opinion in opinions)
    assert summary == "独立意见，不替换答案"


def test_missing_one_category_cannot_be_passed():
    payload = report()
    payload["opinions"].pop()
    with pytest.raises(AnswerError) as caught:
        normalize_opinions(payload, targets=[("p1", None)])
    assert caught.value.code == "incomplete_verification_opinions"


@pytest.mark.parametrize("changes", [{"problem_id": "outside"}, {"part_id": "unknown"}, {"code": "confidence"},
                                     {"outcome": None}, {"detail": ""}, {"detail": None},
                                     {"problem_id": []}, {"part_id": {}}, {"code": []}])
def test_invalid_or_out_of_scope_opinions_rejected(changes):
    payload = report()
    payload["opinions"][0].update(changes)
    with pytest.raises(AnswerError):
        normalize_opinions(payload, targets=[("p1", None)])


def test_multiple_targets_each_need_four_categories():
    payload = report(part_id="part-a")
    payload["opinions"].extend(report(identity="p2")["opinions"])
    assert normalize_opinions(payload, targets=[("p1", "part-a"), ("p2", None)])[2] == "passed"
    with pytest.raises(AnswerError):
        normalize_opinions(report(part_id="part-a"), targets=[("p1", "part-a"), ("p2", None)])


def test_verification_does_not_mutate_saved_input():
    payload = report("unknown")
    original = deepcopy(payload)
    normalize_opinions(payload, targets=[("p1", None)])
    assert payload == original


def snapshot():
    return versions_snapshot([{"problem_id": "p1", "content_revision": 2,
                               "answer_field_versions": {"answer": 1, "steps": 2, "parts/part-a/answer": 3}}])


def test_current_opinion_not_stale_until_checked_content_or_answer_changes():
    saved = snapshot()
    assert not verification_is_stale(saved, deepcopy(saved))
    current = deepcopy(saved)
    current["p1"]["content_revision"] = 3
    assert verification_is_stale(saved, current)
    current = deepcopy(saved)
    current["p1"]["answer_field_versions"]["parts/part-a/answer"] = 4
    assert verification_is_stale(saved, current)


def test_scope_add_remove_and_unknown_basis_are_stale():
    saved = snapshot()
    assert verification_is_stale(saved, {})
    assert verification_is_stale({}, saved)
    assert verification_is_stale(saved, {**saved, "p2": saved["p1"]})
    assert verification_is_stale(saved, {"p1": {"content_revision": 2}})


@pytest.mark.parametrize("versions", [{"answer": None}, {"answer": True}, {"answer": -1}, {"answer": 1.0}, []])
def test_unknown_field_versions_not_fabricated_as_zero(versions):
    with pytest.raises(AnswerError):
        versions_snapshot([{"problem_id": "p1", "content_revision": 2, "answer_field_versions": versions}])


def test_actual_m0_verification_utc_and_stale_fields():
    dto = VerificationOut(id="v1", status="skipped", created_at=datetime(2026, 12, 2), is_stale=True,
                          skip_reason="老师明确跳过", answer_field_versions={"answer": 2})
    output = dto.model_dump(mode="json")
    assert output["created_at"] == "2026-12-02T00:00:00Z"
    assert output["is_stale"] is True and output["answer_field_versions"] == {"answer": 2}
