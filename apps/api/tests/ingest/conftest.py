"""Ingest 测试 fixtures"""

import io
import tempfile
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, Document, Job


@pytest.fixture
def temp_dir():
    """创建临时目录"""
    with tempfile.TemporaryDirectory() as d:
        yield Path(d)


@pytest.fixture
def test_db():
    """创建内存数据库会话"""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()


@pytest.fixture
def sample_pdf_bytes():
    """返回一个最小的有效 PDF"""
    # 最小有效 PDF 结构
    return b"""%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R>>endobj
xref
0 4
0000000000 65535 f 
0000000009 00000 n 
0000000052 00000 n 
0000000101 00000 n 
trailer<</Size 4/Root 1 0 R>>
startxref
170
%%EOF"""


@pytest.fixture
def sample_image_bytes():
    """返回一个最小的有效 PNG"""
    img = Image.new("RGB", (100, 100), color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def sample_document(test_db):
    """创建示例文档"""
    doc = Document(
        id="test_doc_123",
        subject="math",
        source_name="test.pdf",
        page_count=1,
        import_mode="full",
    )
    test_db.add(doc)
    test_db.commit()
    return doc


@pytest.fixture
def sample_job(test_db, sample_document):
    """创建示例任务"""
    job = Job(
        id="test_job_123",
        document_id=sample_document.id,
        job_kind="import",
        stage="render",
        status="queued",
    )
    test_db.add(job)
    test_db.commit()
    return job
