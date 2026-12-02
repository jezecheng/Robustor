"""Legacy envelopes may remain readable, but V3 identity/version cannot be guessed."""

import pytest
from pydantic import ValidationError

from app.schemas import IngestConfirmProblem, IngestPreviewProblem


def data():
    return {"page": 1, "number": "1", "section": "选择题", "stem": "原题", "has_figure": False}


def test_preview_roundtrips_stable_identity():
    result = IngestPreviewProblem(
        **data(), problem_id="problem-1", source_key="source-1", expected_revision=3
    ).model_dump()
    assert result["problem_id"] == "problem-1"
    assert result["source_key"] == "source-1"
    assert result["expected_revision"] == 3


def test_editable_labels_are_not_identity():
    result = IngestConfirmProblem(
        **{**data(), "number": "99", "section": "新大题", "stem": "已校正"},
        problem_id="problem-1", source_key="source-1", expected_revision=3,
    )
    assert result.problem_id == "problem-1"
    assert result.source_key == "source-1"
    assert result.number == "99"


@pytest.mark.parametrize("revision", [True, False, 0, -1, "1", 1.5])
def test_confirmation_rejects_invalid_revision(revision):
    with pytest.raises(ValidationError):
        IngestConfirmProblem(**data(), expected_revision=revision)


def test_old_envelope_does_not_invent_an_identity():
    result = IngestConfirmProblem(**data())
    assert result.problem_id is None
    assert result.source_key is None
    assert result.expected_revision is None
