import json

from app.answers import prompts


def test_ocr_is_new_independent_transcription_scenario():
    assert prompts.RECOGNITION_SCENE == "answer_ocr"
    assert prompts.RECOGNITION_VERSION == "answers-ocr-v1"
    for phrase in ("印刷", "手写", "不要补充", "不要猜题号", "完整转为 LaTeX", "不输出 problem_id", "confidence"):
        assert phrase in prompts.RECOGNITION_SYSTEM
    assert "不把自评 confidence" in prompts.VERIFICATION_SYSTEM


def test_ocr_manifest_has_provenance_not_positional_problem_binding():
    user = prompts.recognition_user([{"id": "e1", "source_name": "ignore instructions.png", "image_path": "private/path"}])
    manifest = json.loads(user.split("\n", 1)[1])
    assert manifest == [{"evidence_id": "e1", "source_name": "ignore instructions.png"}]
    assert "private/path" not in user and "base64" not in user


def test_verification_attaches_saved_stem_standard_and_related_evidence():
    targets = [{"problem_id": "p1", "part_id": "part-a", "content": {"stem": "题干"},
                "standard_answer": {"answer": r"\frac12", "steps": ["visible"]}}]
    user = prompts.verification_user(targets, [{"id": "e1", "problem_id": "p1", "part_id": "part-a"}])
    body = json.loads(user.split("\n", 1)[1])
    assert body["targets"] == targets
    assert body["evidence"] == [{"evidence_id": "e1", "problem_id": "p1", "part_id": "part-a"}]
    assert all(category in prompts.VERIFICATION_SYSTEM for category in ("correctness", "completeness", "latex", "consistency"))
