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
    assert "不使用 LaTeX，全部纯文本；只输出严格 JSON" in english["extract_system"]
    assert "英文原文、大小写、标点必须原样保留，不翻译、不改写、不纠错" in english["extract_system"]
    for scenario in ("analysis", "solution", "page", "answer_read"):
        assert "不要使用 LaTeX" in english[f"{scenario}_system"]

    physics = get_profile("physics")
    assert "单位" in physics["analysis_user"].template
    assert "义务教育物理课程标准" in physics["analysis_user"].template


def test_english_skips_listening_and_writes_model_essay():
    english = get_profile("english")
    extract = english["extract_user"].template
    assert "Part 1 Listening 整段不入库" in english["extract_system"]
    assert "Part 1 Listening 从标题开始到下一个笔试 Part 之前，整段不输出。本页只有听力时 problems 返回 []" in extract
    assert "$previous_context" in extract
    assert "按图像实际印刷逐字抄录，不纠错、不补词、不改写" in extract
    assert "英式/美式拼写原样保留" in extract
    assert "看不清标 [无法辨认]" in extract
    assert "文章不得摘要、漏段、跳行或重排" in extract
    assert "各子题的题干和选项（放入 sub_questions）" in english["extract_system"]
    assert "阅读选择：每题一个子题，stem 写完整问题，options 列出全部选项" in extract
    assert "本页未完（文章/题组延续到后页）：continues=true" in extract
    assert "本页是续页（接续上页内容）：continued=true，合并后输出完整内容" in extract
    for scenario in ("analysis", "solution"):
        template = english[f"{scenario}_user"].template
        assert "上海市中考英语书面表达的评分要求" in template
        assert "answer 直接给出一篇完整的英文范文（不是提纲、不是中文要点），覆盖题目全部内容要点" in template
        assert "词数不少于 60 词" in template
        assert "steps 按老师教写作的顺序展开：审题列要点" in template
        assert "搭三段式框架" in template
        assert '"parts"' in template and '"number": "21"' in template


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
