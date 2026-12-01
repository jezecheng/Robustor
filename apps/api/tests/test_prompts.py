from string import Template

import pytest

from app.exam.prompts import (
    PROMPT_VERSION,
    SCENARIO_KEYS,
    SUBJECT_CATALOG,
    SUBJECT_PROFILES,
    detect_subject_user,
    get_profile,
)


def test_registered_subjects_are_complete():
    assert PROMPT_VERSION
    assert set(SUBJECT_PROFILES) == {"math", "physics", "english"}
    assert {item["key"] for item in SUBJECT_CATALOG} == set(SUBJECT_PROFILES)
    for item in SUBJECT_CATALOG:
        assert item["label"] and item["short_label"] and item["curriculum"]


@pytest.mark.parametrize("subject", list(SUBJECT_PROFILES))
def test_every_subject_has_all_scenarios(subject):
    profile = get_profile(subject)
    for scenario in SCENARIO_KEYS:
        assert profile[f"{scenario}_system"].strip(), f"{subject}.{scenario} system 为空"
        assert isinstance(profile[f"{scenario}_user"], Template), f"{subject}.{scenario} 不是 Template"


@pytest.mark.parametrize("subject", list(SUBJECT_PROFILES))
@pytest.mark.parametrize("scenario", list(SCENARIO_KEYS))
def test_templates_render_with_dummy_values(subject, scenario):
    template = get_profile(subject)[f"{scenario}_user"]
    template.substitute({name: "X" for name in template.get_identifiers()})


def test_detect_prompt_lists_every_registered_subject():
    text = detect_subject_user()
    for key in SUBJECT_PROFILES:
        assert key in text


def test_english_is_plain_text_and_physics_keeps_units():
    english = get_profile("english")
    assert english["text_mode"] == "plain"
    assert "不要使用 LaTeX" in english["extract_system"]

    physics = get_profile("physics")
    assert "单位" in physics["analysis_user"].template
    assert "义务教育物理课程标准" in physics["analysis_user"].template


def test_english_skips_listening_and_writes_model_essay():
    english = get_profile("english")
    assert "听力不入库" in english["extract_user"].template
    assert "$previous_context" in english["extract_user"].template
    assert "逐字保真优先于语法正确" in english["extract_user"].template
    assert "equalled" in english["extract_user"].template
    for scenario in ("analysis", "solution"):
        template = english[f"{scenario}_user"].template
        assert "上海市中考" in template
        assert "完整" in template and "范文" in template


def test_physics_treats_topic_heading_as_problem():
    extract = get_profile("physics")["extract_user"].template
    assert "章节标题当作题目" in extract
    assert "科学安排饮食和运动" in extract


def test_unknown_subject_is_rejected_with_supported_list():
    with pytest.raises(ValueError) as exc_info:
        get_profile("chemistry")
    message = str(exc_info.value)
    assert "暂不支持" in message
    assert "math" in message and "physics" in message and "english" in message
