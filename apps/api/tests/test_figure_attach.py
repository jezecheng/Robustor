"""测试手动截图附加功能"""

import base64
import io

import pytest
from fastapi import HTTPException
from PIL import Image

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
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture
def storage(tmp_path, monkeypatch):
    """创建临时存储"""
    from app.ingest import payload

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    # DATA_DIR 已在模块导入时冻结；仅改 env 不会重定向 helper 的写入。
    monkeypatch.setattr(payload, "DATA_DIR", data_dir)
    return Storage(data_dir=data_dir)


@pytest.fixture
def document(session):
    """创建测试文档"""
    doc = Document(
        id="test-doc-001",
        source_name="测试试卷",
        subject="math",
        publication_status="draft",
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


def _png_bytes(color="red"):
    """使用 Pillow 写入真正 CRC 有效的 1x1 PNG，而非手拼坏 IDAT。"""
    stream = io.BytesIO()
    with Image.new("RGB", (1, 1), color) as image:
        image.save(stream, format="PNG")
    return stream.getvalue()


def create_test_png_dataurl(color="red"):
    encoded = base64.b64encode(_png_bytes(color)).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _files(storage):
    return {str(path.relative_to(storage.data_dir)): path.read_bytes()
            for path in storage.data_dir.rglob("*") if path.is_file()}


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
    assert images[0].sort_order == 0
    
    # 验证文件实际存在
    file_path = storage.data_dir / images[0].image_path
    assert file_path.exists()
    assert file_path.resolve().is_relative_to(storage.data_dir.resolve())
    assert file_path.read_bytes() == _png_bytes()
    with Image.open(file_path) as image:
        assert image.format == "PNG" and image.size == (1, 1)
        image.verify()


def test_attach_figures_multiple(session, storage, problem):
    """测试附加多张配图"""
    dataurl1 = create_test_png_dataurl()
    dataurl2 = create_test_png_dataurl("blue")
    
    _attach_figures(session, problem, [dataurl1, dataurl2])
    session.commit()
    
    images = session.query(ProblemImage).filter(
        ProblemImage.problem_id == problem.id
    ).order_by(ProblemImage.sort_order).all()
    
    assert len(images) == 2
    assert {img.caption for img in images} == {"配图1", "配图2"}
    assert [img.sort_order for img in images] == [0, 1]
    assert len({img.image_path for img in images}) == 2
    assert [storage.read(img.image_path) for img in images] == [_png_bytes(), _png_bytes("blue")]


def test_attach_figures_no_duplicates(session, storage, problem):
    """测试不重复添加相同路径"""
    dataurl = create_test_png_dataurl()
    
    # 第一次附加
    _attach_figures(session, problem, [dataurl])
    session.commit()
    
    first_image = session.query(ProblemImage).filter(ProblemImage.problem_id == problem.id).one()
    before = (first_image.id, first_image.image_path, first_image.caption, first_image.sort_order)
    before_files = _files(storage)
    # 相同位置、相同内容的摘要生成稳定路径；重复请求不能再添加行或改文件。
    _attach_figures(session, problem, [dataurl])
    session.commit()
    
    images = session.query(ProblemImage).filter(
        ProblemImage.problem_id == problem.id
    ).all()
    
    # 因为路径相同，第二次不会添加
    assert len(images) == 1
    assert (images[0].id, images[0].image_path, images[0].caption, images[0].sort_order) == before
    assert _files(storage) == before_files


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
    """本题已经验证/绑定的真实图片路径可以复用，不能伪造任意路径。"""
    _attach_figures(session, problem, [create_test_png_dataurl()])
    session.commit()
    existing = session.query(ProblemImage).filter(ProblemImage.problem_id == problem.id).one()
    rel_path = existing.image_path
    before = (existing.id, existing.image_path, existing.caption, existing.sort_order)
    assert storage.read(rel_path) == _png_bytes()
    _attach_figures(session, problem, [rel_path])
    session.commit()
    
    images = session.query(ProblemImage).filter(
        ProblemImage.problem_id == problem.id
    ).all()
    
    assert len(images) == 1
    assert images[0].image_path == rel_path
    assert (images[0].id, images[0].image_path, images[0].caption, images[0].sort_order) == before
    assert storage.read(rel_path) == _png_bytes()


@pytest.mark.parametrize("kind", ("bad_crc", "invalid_base64", "not_an_image", "missing_base64"))
def test_attach_figures_rejects_invalid_content_without_writes(session, storage, problem, kind):
    content = _png_bytes()
    if kind == "bad_crc":
        corrupt = bytearray(content)
        corrupt[corrupt.index(b"IDAT") + 4] ^= 1
        content = bytes(corrupt)
        with Image.open(io.BytesIO(content)) as image:
            with pytest.raises(SyntaxError, match="bad header checksum"):
                image.verify()
    elif kind == "not_an_image":
        content = b"not a PNG"
    encoded = base64.b64encode(content).decode("ascii")
    value = f"data:image/png;base64,{encoded}"
    if kind == "invalid_base64":
        value = "data:image/png;base64,not-valid-base64!"
    elif kind == "missing_base64":
        value = f"data:image/png,{encoded}"
    before = _files(storage)
    with pytest.raises(HTTPException) as error:
        _attach_figures(session, problem, [value])
    assert error.value.status_code == 422 and error.value.detail["code"] == "invalid_image"
    assert session.query(ProblemImage).filter(ProblemImage.problem_id == problem.id).count() == 0
    assert _files(storage) == before


@pytest.mark.parametrize("kind", ("missing", "unbound", "other_document", "traversal", "absolute", "remote"))
def test_attach_figures_rejects_untrusted_paths_without_writes(session, storage, problem, tmp_path, kind):
    outside = tmp_path / "outside.png"
    outside.write_bytes(_png_bytes("blue"))
    paths = {
        "missing": "media/figures/missing.png",
        "unbound": f"media/pages/{problem.document_id}/p1.png",
        "other_document": "media/pages/other-document/p1.png",
        "traversal": "../outside.png",
        "absolute": str(outside),
        "remote": "https://example.test/image.png",
    }
    value = paths[kind]
    if kind in ("unbound", "other_document"):
        path = storage.abs(value)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_png_bytes("blue"))
    before = _files(storage)
    with pytest.raises(HTTPException) as error:
        _attach_figures(session, problem, [value])
    assert error.value.status_code == 422 and error.value.detail["code"] == "invalid_image_source"
    assert session.query(ProblemImage).filter(ProblemImage.problem_id == problem.id).count() == 0
    assert _files(storage) == before
    assert outside.read_bytes() == _png_bytes("blue")


def test_attach_figures_cannot_reuse_another_problems_verified_image(session, storage, problem):
    other = Problem(document_id=problem.document_id, subject="math", status="draft")
    session.add(other)
    session.commit()
    _attach_figures(session, other, [create_test_png_dataurl("blue")])
    session.commit()
    image = session.query(ProblemImage).filter(ProblemImage.problem_id == other.id).one()
    before = _files(storage)
    with pytest.raises(HTTPException) as error:
        _attach_figures(session, problem, [image.image_path])
    assert error.value.status_code == 422 and error.value.detail["code"] == "invalid_image_source"
    assert session.query(ProblemImage).filter(ProblemImage.problem_id == problem.id).count() == 0
    assert session.query(ProblemImage).filter(ProblemImage.problem_id == other.id).count() == 1
    assert _files(storage) == before


def test_attach_figures_published_document_is_read_only(session, storage, problem, document):
    _attach_figures(session, problem, [create_test_png_dataurl()])
    session.commit()
    before = _files(storage)
    document.publication_status = "published"
    session.commit()
    with pytest.raises(HTTPException) as error:
        _attach_figures(session, problem, [create_test_png_dataurl("blue")])
    assert error.value.status_code == 409 and error.value.detail["code"] == "published_read_only"
    assert session.query(ProblemImage).filter(ProblemImage.problem_id == problem.id).count() == 1
    assert _files(storage) == before
