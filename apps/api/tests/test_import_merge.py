"""整卷入库时拖拽合并题目的入库逻辑测试。"""

from __future__ import annotations

from app.db import SessionLocal
from app.models import Document, Problem
from app.routes.exam import _import_paper_problems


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
