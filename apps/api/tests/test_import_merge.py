"""整卷入库时拖拽合并题目的入库逻辑测试。"""

from __future__ import annotations

from app.db import SessionLocal
from app.models import Document, Problem
from app.routes.exam import _import_paper_problems


def test_merge_import_only_drops_matching_section(client):
    """题号在不同大题里重复时，只删除被合并的那一道，不能牵连同号的其他大题。"""
    with SessionLocal() as session:
        document = Document(subject="physics", source_name="merge-dup-number", page_count=1)
        session.add(document)
        session.flush()
        keep = Problem(
            document_id=document.id,
            subject="physics",
            section="一、选择题",
            number="1",
            stem_latex="A",
            stem_text="A",
            status="pending",
        )
        survivor = Problem(
            document_id=document.id,
            subject="physics",
            section="二、填空题",
            number="1",
            stem_latex="B",
            stem_text="B",
            status="pending",
        )
        absorbed = Problem(
            document_id=document.id,
            subject="physics",
            section="三、计算题",
            number="1",
            stem_latex="C",
            stem_text="C",
            status="pending",
        )
        session.add_all([keep, survivor, absorbed])
        session.commit()
        doc_id = document.id
        keep_id, survivor_id, absorbed_id = keep.id, survivor.id, absorbed.id

    try:
        with SessionLocal() as session:
            imported = _import_paper_problems(
                session,
                doc_id,
                [{"section": "二、填空题", "number": "1", "stem": "B\n\nC"}],
                {},
                ["三、计算题||1"],
            )

        with SessionLocal() as session:
            assert imported == [survivor_id]
            assert session.get(Problem, keep_id) is not None
            assert session.get(Problem, absorbed_id) is None
            merged = session.get(Problem, survivor_id)
            assert merged is not None
            assert merged.stem_latex == "B\n\nC"
    finally:
        with SessionLocal() as session:
            session.query(Problem).filter(Problem.document_id == doc_id).delete(
                synchronize_session=False
            )
            document = session.get(Document, doc_id)
            if document is not None:
                session.delete(document)
            session.commit()


def test_merge_import_absorbs_problem(client):
    with SessionLocal() as session:
        document = Document(subject="math", source_name="merge-test", page_count=1)
        session.add(document)
        session.flush()
        first = Problem(
            document_id=document.id,
            subject="math",
            section="一、选择题",
            number="1",
            stem_latex="A",
            stem_text="A",
            status="pending",
        )
        second = Problem(
            document_id=document.id,
            subject="math",
            section="一、选择题",
            number="2",
            stem_latex="B",
            stem_text="B",
            status="pending",
        )
        session.add_all([first, second])
        session.commit()
        doc_id, first_id, second_id = document.id, first.id, second.id

    try:
        with SessionLocal() as session:
            imported = _import_paper_problems(
                session,
                doc_id,
                [{"section": "一、选择题", "number": "1", "stem": "A\n\nB"}],
                {},
                ["2"],
            )

        with SessionLocal() as session:
            assert imported == [first_id]
            survivor = session.get(Problem, first_id)
            assert survivor is not None
            assert survivor.status == "confirmed"
            assert survivor.is_wrong is False
            assert survivor.stem_latex == "A\n\nB"
            assert session.get(Problem, second_id) is None
    finally:
        with SessionLocal() as session:
            session.query(Problem).filter(Problem.document_id == doc_id).delete(
                synchronize_session=False
            )
            document = session.get(Document, doc_id)
            if document is not None:
                session.delete(document)
            session.commit()
