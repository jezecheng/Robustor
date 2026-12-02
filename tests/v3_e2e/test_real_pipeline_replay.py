"""Strict private-paper extraction/draft replay, not publishing or billing QA.

Run via the safety runner with PYTEST_ADDOPTS='-k real_pipeline',
RB_V3_REAL_FIXTURE_ROOT, RB_V3_REAL_ENGLISH_PDF and RB_V3_REAL_REPLAY_REQUIRED=1.
Private expected/raw JSON is never rewritten to force a passing comparison.
"""

import copy
import os
import re
from collections import Counter
from pathlib import Path

import pytest

from real_fixture_support import (
    Replay, child_nodes, children_projection, difference_paths, load_paper,
    parent_projection, write_json,
)

PAPERS = (("english", "english"), ("math/week4", "math"), ("math/week7", "math"), ("physics", "physics"))


@pytest.fixture(scope="module")
def real_registry():
    return {}


@pytest.fixture(scope="module", params=PAPERS, ids=[paper[0] for paper in PAPERS])
def real_replay(request, qa_sandbox, real_registry):
    root_value = os.environ.get("RB_V3_REAL_FIXTURE_ROOT")
    if not root_value:
        if os.environ.get("RB_V3_REAL_REPLAY_REQUIRED") == "1":
            pytest.fail("Private replay requires RB_V3_REAL_FIXTURE_ROOT")
        pytest.skip("Private source material is not configured; this is not a replay pass")
    root = Path(root_value).expanduser().resolve()
    assert root.is_dir()
    name, subject = request.param
    paper = load_paper(root, name, subject)
    patch = pytest.MonkeyPatch()
    try:
        replay = Replay(paper, qa_sandbox.parent / "real-paper-replay" / name.replace("/", "-"), patch)
        real_registry[name] = replay
        yield replay
    finally:
        paper.verify_unchanged()
        patch.undo()


def projected(replay, descriptions=False):
    actual = []
    for row in replay.snapshot["problems"]:
        actual.append(parent_projection({**row["content"], "number": row["number"], "section": row["section"],
                                         "has_figure": row["has_figure"]}, descriptions=descriptions))
    expected = [parent_projection(row, descriptions=descriptions) for row in replay.paper.problems]
    return expected, actual


def test_real_pipeline_accepts_raw_pages_and_counts_original_questions(real_replay):
    replay = real_replay
    snapshot = replay.snapshot
    assert all(stage["ok"] for stage in snapshot["stage_results"]["stages"].values())
    assert snapshot["stage_results"]["stages"]["extract"]["stats"]["pages_failed"] == 0
    assert len(replay.calls) == len(replay.paper.payloads)
    assert len(snapshot["pages"]) == replay.paper.page_count
    assert all(row["subject"] == replay.paper.subject for row in snapshot["problems"])
    expected = [row["number"] for row in replay.paper.problems]
    actual = [row["number"] for row in snapshot["problems"]]
    write_json(replay.output / "counts.json", {"expected": expected, "actual": actual, "duplicate_numbers": [key for key, count in Counter(actual).items() if count > 1]})
    assert actual == expected, f"Original parent numbering/count mismatch; see {replay.output / 'counts.json'}"
    if replay.paper.subject == "english":
        leaves = []
        for row in snapshot["problems"]:
            parts = list(child_nodes(row["content"]))
            leaves.extend(child["number"] for child in parts if not child.get("parts") and not child.get("sub_questions")) if parts else leaves.append(row["number"])
        assert leaves == replay.paper.expected["expected_leaf_numbers"]


def test_real_pipeline_exact_parent_and_recursive_child_content(real_replay):
    expected, actual = projected(real_replay)
    differences = difference_paths(expected, actual)
    write_json(real_replay.output / "content-comparison.json", {"expected": expected, "actual": actual, "difference_paths": differences})
    assert not differences, f"Exact parent/child differences: {differences[:20]}; full values remain in private tmp"


def test_real_pipeline_exact_figure_descriptions(real_replay):
    expected, actual = projected(real_replay, descriptions=True)
    # Isolate description comparisons from the independently tested text content.
    def figures(parents):
        def children(items):
            return [{"number": item["number"], "has_figure": item["has_figure"], "figure_desc": item["figure_desc"], "children": children(item["children"])} for item in items]
        return [{"number": item["number"], "has_figure": item["has_figure"], "figure_desc": item["figure_desc"], "children": children(item["children"])} for item in parents]
    expected, actual = figures(expected), figures(actual)
    differences = difference_paths(expected, actual)
    write_json(real_replay.output / "figure-comparison.json", {"expected": expected, "actual": actual, "difference_paths": differences})
    assert not differences, f"Strict merged oracle figure differences: {differences[:20]}; do not normalize them away"


def test_real_pipeline_stable_recursive_ids_and_checkpoint_retry(real_replay, real_registry):
    replay = real_replay
    before = copy.deepcopy(replay.snapshot)
    identities = [(row["id"], row["source_key"], [child.get("part_id") for child in child_nodes(row["content"])]) for row in before["problems"]]
    page_ids = [(page["id"], page["original_path"], page["original_sha256"]) for page in before["pages"]]
    calls = len(replay.calls)
    replay.retry()
    after = [(row["id"], row["source_key"], [child.get("part_id") for child in child_nodes(row["content"])]) for row in replay.snapshot["problems"]]
    assert after == identities
    assert len(replay.calls) == calls, "Successful page replay must not issue another model call"
    assert page_ids == [(page["id"], page["original_path"], page["original_sha256"]) for page in replay.snapshot["pages"]]
    ids = [row[0] for row in identities]
    part_ids = [value for row in identities for value in row[2]]
    missing = [row["number"] for row in before["problems"] if any(not child.get("part_id") for child in child_nodes(row["content"]))]
    write_json(replay.output / "identity-comparison.json", {"stable_on_retry": after == identities, "missing_recursive_part_id_parents": missing, "part_ids": part_ids})
    assert not missing, f"Nested child stable IDs missing in parents {missing}"
    assert len(ids) == len(set(ids)) and len(part_ids) == len(set(part_ids)), "IDs must be unique"
    for name, other in real_registry.items():
        if name != replay.paper.name:
            assert set(ids).isdisjoint(row["id"] for row in other.snapshot["problems"])
    assert all(row["subject"] == replay.paper.subject for row in replay.snapshot["problems"])


def test_real_pipeline_original_clean_separation_no_billing_or_answer_application(real_replay):
    replay = real_replay
    snapshot = replay.snapshot
    assert snapshot["publication_status"] == "draft"
    assert snapshot["source_sha256"] == replay.paper.source_sha256
    assert snapshot["ai_usage_rows"] == 0, "Direct context replay must never create Provider usage/HTTP attempt facts"
    assert snapshot["solution_rows"] == 0, "Unverified samples must not become saved answers or publishing readiness"
    assert all(row["status"] == "draft" and row["confirmed_content_revision"] is None for row in snapshot["problems"])
    assert all(page["cleaned_path"] and page["original_path"] != page["cleaned_path"] for page in snapshot["pages"])
    assert [call["image_sha256"] for call in replay.calls] == [page["cleaned_sha256"] for page in snapshot["pages"]]
    from app.exam.vlm import _parse_lenient
    from app.ingest.checkpoints import read_checkpoint
    import json
    for index, payload in enumerate(replay.paper.payloads, start=1):
        # Includes raw uncertainty notes and QA-only page_figures; no invented repair.
        assert read_checkpoint(replay.job_id, f"extract-{index}")["payload"] == payload
    for sample in replay.paper.samples:
        assert _parse_lenient(json.dumps(sample, ensure_ascii=False)) == sample
    replay.verify_sources()


def test_real_pipeline_exact_text_page_spans(real_replay):
    replay = real_replay
    expected = []
    for row in replay.paper.problems:
        if replay.paper.subject == "english":
            start, end = row["page"], row["page_end"]
        elif replay.paper.subject == "math":
            pages = row.get("text_source_pages", row["source_pages"])
            start, end = min(pages), max(pages)
        else:
            source = next(item for item in replay.paper.provenance["numbering"]["parents"] if item["number"] == row["number"])
            start, end = min(source["source_pages"]), max(source["source_pages"])
        expected.append({"number": row["number"], "start": start, "end": end})
    actual = [{"number": row["number"], "start": row["content"]["page_start"], "end": row["content"]["page_end"]} for row in replay.snapshot["problems"]]
    differences = difference_paths(expected, actual)
    write_json(replay.output / "page-span-comparison.json", {"expected": expected, "actual": actual, "difference_paths": differences})
    assert not differences, f"Cross-page text span differences: {differences[:20]}"


def test_real_pipeline_printed_tables_and_subquestion_coverage(real_replay):
    replay = real_replay
    expected_text = "\n".join(row["stem"] for row in replay.paper.problems)
    actual_text = "\n".join(row["content"]["stem"] for row in replay.snapshot["problems"])
    expected_lines = [line for line in expected_text.splitlines() if line.lstrip().startswith("|")]
    actual_lines = [line for line in actual_text.splitlines() if line.lstrip().startswith("|")]
    assert actual_lines == expected_lines, "Printed table rows/units/numbers were altered or lost"
    nodes = sum(len(list(child_nodes(row["content"]))) for row in replay.snapshot["problems"])
    metrics = {"canonical_child_nodes": nodes, "table_lines": len(actual_lines)}
    if replay.paper.subject == "physics":
        # Physics fixture follows the old five-field Prompt: parts exist in
        # printed stem, not as invented sub_questions/parts arrays in raw JSON.
        labels = re.findall(r"(?m)^\([1-4]\)", actual_text)
        nested = re.findall(r"[①②③④⑤]", actual_text)
        table_count = sum(bool(re.fullmatch(r"\|(?:\s*:?-+:?\s*\|)+", line.strip())) for line in actual_lines)
        cells = [cell.strip() for line in actual_lines for cell in line.strip().strip("|").split("|")]
        numeric = sum(bool(re.match(r"^(?:\d|\$\$\d)", cell)) for cell in cells)
        metrics.update(printed_top_level_parts=len(labels), printed_nested_labels=len(nested),
                       printed_leaf_parts=len(labels) - 1 + len(nested), tables=table_count, numeric_cells=numeric)
        assert len(labels) == replay.paper.provenance["counts"]["top_level_subquestions"] == 32
        assert len(nested) == 5 and len(labels) - 1 + len(nested) == 36
        assert table_count == 5 and numeric == 38
    elif replay.paper.subject == "math":
        assert nodes == replay.paper.expected["counts"]["all_sub_question_nodes"]
    else:
        assert nodes == replay.paper.expected["counts"]["sub_questions"] == 46
    write_json(replay.output / "printed-coverage.json", metrics)
