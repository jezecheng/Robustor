"""测试手动截图附加功能"""

import base64
import pytest
from sqlalchemy.orm import Session

from app.models import Document, Problem, ProblemImage
from app.routes.ingest import _attach_figures
from app.storage import Storage


@pytest.fixture
def session(tmp_path):
    """创建临时数据库会话"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.models import Base

    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def storage(tmp_path, monkeypatch):
    """创建临时存储"""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("ROBUSTOR_DATA_DIR", str(data_dir))
    return Storage()


@pytest.fixture
def document(session):
    """创建测试文档"""
    doc = Document(
        id="test-doc-001",
        source_name="测试试卷",
        subject="math",
    )
    session.add(doc)
    session.commit()
    return doc


@pytest.fixture
def problem(session, document):
    """创建测试题目"""
    prob = Problem(
        id="test-prob-001",
        document_id=document.id,
        subject="math",
        section="选择题",
        number="1",
        stem_latex="求 $x^2 + 1 = 0$ 的解",
        stem_text="求 x^2 + 1 = 0 的解",
        status="draft",
    )
    session.add(prob)
    session.commit()
    return prob


def create_test_png_dataurl():
    """创建一个最小的有效 PNG dataUrl"""
    # 1x1 红色像素的 PNG
    png_bytes = bytes([
        0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A,  # PNG signature
        0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52,  # IHDR chunk
        0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,  # 1x1
        0x08, 0x02, 0x00, 0x00, 0x00, 0x90, 0x77, 0x53,
        0xDE, 0x00, 0x00, 0x00, 0x0C, 0x49, 0x44, 0x41,  # IDAT chunk
        0x54, 0x08, 0xD7, 0x63, 0xF8, 0xCF, 0xC0, 0x00,
        0x00, 0x00, 0x03, 0x00, 0x01, 0x00, 0x05, 0xFE,
        0xD4, 0xEF, 0x00, 0x00, 0x00, 0x00, 0x49, 0x45,  # IEND chunk
        0x4E, 0x44, 0xAE, 0x42, 0x60, 0x82,
    ])
    encoded = base64.b64encode(png_bytes).decode('ascii')
    return f"data:image/png;base64,{encoded}"


def test_attach_figures_with_dataurl(session, storage, problem):
    """测试用 dataUrl 附加配图"""
    dataurl = create_test_png_dataurl()
    
    _attach_figures(session, problem, [dataurl])
    session.commit()
    
    # 验证 ProblemImage 被创建
    images = session.query(ProblemImage).filter(
        ProblemImage.problem_id == problem.id
    ).all()
    
    assert len(images) == 1
    assert images[0].caption == "配图1"
    assert images[0].image_path.startswith("media/figures/")
    assert images[0].image_path.endswith(".png")
    
    # 验证文件实际存在
    file_path = storage.data_dir / images[0].image_path
    assert file_path.exists()
    assert file_path.stat().st_size > 0


def test_attach_figures_multiple(session, storage, problem):
    """测试附加多张配图"""
    dataurl1 = create_test_png_dataurl()
    dataurl2 = create_test_png_dataurl()
    
    _attach_figures(session, problem, [dataurl1, dataurl2])
    session.commit()
    
    images = session.query(ProblemImage).filter(
        ProblemImage.problem_id == problem.id
    ).all()
    
    assert len(images) == 2
    assert {img.caption for img in images} == {"配图1", "配图2"}


def test_attach_figures_no_duplicates(session, storage, problem):
    """测试不重复添加相同路径"""
    dataurl = create_test_png_dataurl()
    
    # 第一次附加
    _attach_figures(session, problem, [dataurl])
    session.commit()
    
    # 再次附加相同图片（会生成不同路径因为 idx=0 相同）
    # 实际上相同的 idx 会生成相同路径，所以会跳过
    _attach_figures(session, problem, [dataurl])
    session.commit()
    
    images = session.query(ProblemImage).filter(
        ProblemImage.problem_id == problem.id
    ).all()
    
    # 因为路径相同，第二次不会添加
    assert len(images) == 1


def test_attach_figures_empty_list(session, storage, problem):
    """测试空列表不添加任何图片"""
    _attach_figures(session, problem, [])
    session.commit()
    
    images = session.query(ProblemImage).filter(
        ProblemImage.problem_id == problem.id
    ).all()
    
    assert len(images) == 0


def test_attach_figures_none(session, storage, problem):
    """测试 None 不添加任何图片"""
    _attach_figures(session, problem, None)
    session.commit()
    
    images = session.query(ProblemImage).filter(
        ProblemImage.problem_id == problem.id
    ).all()
    
    assert len(images) == 0


def test_attach_figures_with_path(session, storage, problem):
    """测试用已有路径附加配图"""
    # 先创建一个文件
    fig_dir = storage.data_dir / "media" / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    fig_path = fig_dir / "existing.png"
    fig_path.write_bytes(b"fake png content")
    
    rel_path = "media/figures/existing.png"
    _attach_figures(session, problem, [rel_path])
    session.commit()
    
    images = session.query(ProblemImage).filter(
        ProblemImage.problem_id == problem.id
    ).all()
    
    assert len(images) == 1
    assert images[0].image_path == rel_path
