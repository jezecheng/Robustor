import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = json.loads((Path(__file__).parent / "prompt_baseline.json").read_text())


def test_frozen_prompt_sources_have_no_actual_changes():
    directory = ROOT / "apps/api/app/exam/prompts"
    actual = {
        str(path.relative_to(directory)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in directory.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
    }
    assert actual == BASELINE["files"], "Do not repair old tests by changing frozen Prompts"


def test_frozen_prompts_render_identically_with_same_template_parameters():
    from app.exam.prompts import (
        PROMPT_VERSION, SCENARIO_KEYS, SUBJECT_PROFILES,
        detect_subject_system, detect_subject_user, get_profile,
    )

    snapshot = {"version": PROMPT_VERSION, "scenarios": list(SCENARIO_KEYS), "subjects": {}}
    for subject in sorted(SUBJECT_PROFILES):
        profile = get_profile(subject)
        values = {"text_mode": profile["text_mode"], "scenarios": {}}
        for scenario in SCENARIO_KEYS:
            template = profile[f"{scenario}_user"]
            variables = template.get_identifiers()
            values["scenarios"][scenario] = {
                "system": profile[f"{scenario}_system"],
                "template": template.template,
                "identifiers": variables,
                "rendered": template.substitute({name: "X" for name in variables}),
            }
        snapshot["subjects"][subject] = values
    snapshot["detect_system"] = detect_subject_system()
    snapshot["detect_user"] = detect_subject_user()
    digest = hashlib.sha256(
        json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert PROMPT_VERSION == BASELINE["prompt_version"]
    assert digest == BASELINE["rendered_x_sha256"]
