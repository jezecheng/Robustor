from copy import deepcopy

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.ingest.continuation import continuation_flags, join_fragments
from app.ingest.structure import extracted_content
from app.models import Base, Document, Problem
from app.workflow import apply_ai_candidate, preflight_ai_attempt, prepare_generation
from app.workflow.analysis import missing_answer_paths
from app.workflow.content import flatten_content, iter_parts
from app.workflow.service import patch_problem_analysis, set_problem_locks


def test_incremental_continuation_keeps_both_material_halves_and_source_identity():
    before = {"source_key": "first-slot", "problem_id": "first-id", "stem": "条件 $$AB=AC=$$（续下页）",
              "sub_questions": [], "raw": {"source": "before"}}
    after = {"source_key": "other-slot", "problem_id": "other-id", "stem": "（接上页）$$10\\,cm$$，求值。",
             "sub_questions": [], "raw": {"source": "after"}}
    assert continuation_flags({"continuation": "continues_next_page"}) == (True, False)
    result = join_fragments(before, after, page=2)
    assert result["stem"] == "条件 $$AB=AC=10\\,cm$$，求值。"
    assert (result["source_key"], result["problem_id"], result["page_end"]) == ("first-slot", "first-id", 2)
    assert result["raw_fragments"] == [{"source": "before"}, {"source": "after"}]


def test_recursive_part_ids_and_unambiguous_printed_adapter_keep_original_input():
    raw = {"subject": "physics", "stem": "共用材料\n(1) 第一问\n(2) 第二问\n① 子问甲\n② 子问乙"}
    before = deepcopy(raw)
    content = extracted_content(raw, "source-slot", 1)
    assert raw == before
    ids = [part["part_id"] for part in iter_parts(content)]
    assert len(ids) == len(set(ids)) == 4
    assert ids == [part["part_id"] for part in iter_parts(extracted_content(raw, "source-slot", 1))]
    assert flatten_content(content) == raw["stem"]
    assert not extracted_content({"subject": "math", "stem": "条件①与②均成立。"}, "inline", 1)["parts"]


def test_nested_leaf_answers_locks_versions_and_publish_completeness(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'nested.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    content = extracted_content({"subject": "physics", "stem": "共用材料\n(1) 第一问\n(2) 第二问\n① 子问甲\n② 子问乙"}, "source-slot", 1)
    nodes = list(iter_parts(content))
    first, parent, a, b = [part["part_id"] for part in nodes]
    payload = {"answer": "原始汇总不可替代叶答案", "parts": [{"number": "(1)", "answer": "first"},
        {"number": "(2)", "answer": "summary ignored", "parts": [{"number": "①", "answer": "a"}, {"number": "②", "answer": "b"}]}]}
    with factory() as session:
        session.add(Document(id="document", subject="physics", publication_status="draft"))
        session.add(Problem(id="problem", document_id="document", subject="physics", content_json=content,
                            stem_latex=flatten_content(content), confirmed_content_revision=1))
        session.commit()
    with factory() as session:
        plan = prepare_generation(session, "document", ["problem"], update_paths=["answer"])
        assert set(plan.update_paths["problem"]) == {f"parts/{identity}/answer" for identity in (first, a, b)}
        session.commit()
    with factory() as session:
        result = apply_ai_candidate(session, "problem", payload, plan.snapshots["problem"], plan.update_paths["problem"])
        assert not result.unmatched_parts and not missing_answer_paths(result.value, content)
        assert result.value["answer"] == "(1) first\n\n(2)① a\n\n(2)② b"
        session.commit()
    with factory() as session:
        old = prepare_generation(session, "document", ["problem"], update_paths=["answer"])
        session.commit()
    with factory() as session:
        problem = session.get(Problem, "problem")
        problem = patch_problem_analysis(session, "problem", {"parts": [{"part_id": b, "answer": "teacher"}]}, expected_revision=problem.revision, actor_id=None)
        set_problem_locks(session, "problem", {f"parts/{a}/answer": True}, expected_revision=problem.revision, actor_id=None)
        session.commit()
    with factory() as session:
        changed = deepcopy(payload)
        changed["parts"][0]["answer"] = "new first"
        result = apply_ai_candidate(session, "problem", changed, old.snapshots["problem"], old.update_paths["problem"])
        answers = {part["part_id"]: part.get("answer") for part in result.value["parts"]}
        # Keep B1's frozen overlapping root/module version semantics: a manual
        # multipart summary change also fences this old queue representation.
        assert answers[first] == "first" and answers[a] == "a" and answers[b] == "teacher"
        assert any(issue.code == "field_version_conflict" for issue in result.conflicts)
        session.commit()
    with factory() as session:
        fresh = prepare_generation(session, "document", ["problem"], update_paths=[f"parts/{first}/answer"])
        session.commit()
    with factory() as session:
        result = apply_ai_candidate(session, "problem", changed, fresh.snapshots["problem"], fresh.update_paths["problem"])
        assert {part["part_id"]: part.get("answer") for part in result.value["parts"]}[first] == "new first"
        session.commit()
    with factory() as session:
        problem = session.get(Problem, "problem")
        set_problem_locks(session, "problem", {f"parts/{parent}/answer": True}, expected_revision=problem.revision, actor_id=None)
        session.commit()
    with factory() as session:
        assert not preflight_ai_attempt(session, "problem", old.snapshots["problem"], [f"parts/{a}/answer", f"parts/{b}/answer"]).should_call
        assert set(missing_answer_paths({"parts": [{"part_id": parent, "answer": "fake complete summary"}]}, content)) == {f"parts/{identity}/answer" for identity in (first, a, b)}
    engine.dispose()
