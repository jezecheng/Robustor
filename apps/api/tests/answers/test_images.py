import base64
import io
import stat
from dataclasses import replace

import pytest
from PIL import Image

from app.answers import images
from app.answers.errors import AnswerError


def picture(fmt="PNG", size=(24, 16)):
    output = io.BytesIO()
    Image.new("RGB", size, color="white").save(output, format=fmt)
    return output.getvalue()


@pytest.mark.parametrize("fmt,mime,suffix", [("PNG", "image/png", ".png"), ("JPEG", "image/jpeg", ".jpg"), ("WEBP", "image/webp", ".webp")])
def test_real_static_images(fmt, mime, suffix):
    data = picture(fmt)
    safe = images.validate_image(data, mime, source_name="../../answer.jpg")
    assert safe.data == data
    assert (safe.width, safe.height) == (24, 16)
    assert safe.mime_type == mime and safe.suffix == suffix
    assert len(safe.sha256) == 64 and safe.source_name == "answer.jpg"


@pytest.mark.parametrize("value", [
    "https://example.invalid/answers.png", "file:///etc/passwd", "javascript:alert(1)",
    "data:image/svg+xml;base64,PHN2Zz4=", "data:image/gif;base64,R0lGODlh",
    "data:image/png;utf8,hello", "data:image/png;charset=utf-8;base64,AAAA",
    "data:image/png;base64,%%", "data:image/png;base64,AA", "data:image/png;base64,",
    "data:image/png;base64,A A A A", 42,
])
def test_data_url_rejects_external_unsafe_or_invalid_inputs(value):
    with pytest.raises(AnswerError) as caught:
        images.decode_data_url(value)
    assert caught.value.status_code == 422


def test_pasted_data_url_preserves_original_bytes():
    data = picture()
    value = "data:image/png;base64," + base64.b64encode(data).decode()
    safe = images.decode_data_url(value)
    assert safe.data == data and safe.source_name == "pasted-answer"


def test_size_bounded_before_base64_decode(monkeypatch):
    monkeypatch.setattr(images, "MAX_DATA_URL_CHARS", 32)
    monkeypatch.setattr(images.base64, "b64decode", lambda *args, **kwargs: pytest.fail("must bound before decoding"))
    with pytest.raises(AnswerError) as caught:
        images.decode_data_url("data:image/png;base64," + "A" * 100)
    assert caught.value.status_code == 413


@pytest.mark.parametrize("data,mime,code", [
    (b"", "image/png", "invalid_answer_image"),
    (b"<html>not an image</html>", "image/png", "invalid_answer_image"),
    (b"<svg/>", "image/svg+xml", "unsupported_answer_image_type"),
    (picture(), "image/jpeg", "answer_image_type_mismatch"),
    (picture(), "application/octet-stream", "unsupported_answer_image_type"),
    (picture("JPEG")[:80], "image/jpeg", "invalid_answer_image"),
])
def test_image_content_validation(data, mime, code):
    with pytest.raises(AnswerError) as caught:
        images.validate_image(data, mime)
    assert caught.value.code == code


def test_pixel_and_edge_limits_before_pixel_load(monkeypatch):
    data = picture(size=(20, 20))
    monkeypatch.setattr(images, "MAX_IMAGE_PIXELS", 399)
    with pytest.raises(AnswerError) as caught:
        images.validate_image(data, "image/png")
    assert caught.value.status_code == 413
    monkeypatch.setattr(images, "MAX_IMAGE_PIXELS", 400)
    assert images.validate_image(data, "image/png").width == 20
    monkeypatch.setattr(images, "MAX_IMAGE_EDGE", 19)
    with pytest.raises(AnswerError) as caught:
        images.validate_image(data, "image/png")
    assert caught.value.code == "answer_image_pixels_exceeded"


def test_file_byte_limit(monkeypatch):
    data = picture()
    monkeypatch.setattr(images, "MAX_IMAGE_BYTES", len(data) - 1)
    with pytest.raises(AnswerError) as caught:
        images.validate_image(data, "image/png")
    assert caught.value.status_code == 413


def test_animated_png_is_not_a_single_evidence_image():
    output = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(output, format="PNG", save_all=True,
                                            append_images=[Image.new("RGB", (16, 16), "black")], duration=100)
    with pytest.raises(AnswerError) as caught:
        images.validate_image(output.getvalue(), "image/png")
    assert caught.value.code == "animated_answer_image"


def test_batch_limits(monkeypatch):
    safe = images.validate_image(picture(), "image/png")
    with pytest.raises(AnswerError) as caught:
        images.validate_image_batch([])
    assert caught.value.code == "answer_images_required"
    with pytest.raises(AnswerError) as caught:
        images.validate_image_batch([safe] * 13)
    assert caught.value.code == "too_many_answer_images"
    monkeypatch.setattr(images, "MAX_TOTAL_BYTES", len(safe.data))
    with pytest.raises(AnswerError) as caught:
        images.validate_image_batch([safe, safe])
    assert caught.value.status_code == 413
    monkeypatch.setattr(images, "MAX_TOTAL_BYTES", len(safe.data) * 2)
    monkeypatch.setattr(images, "MAX_TOTAL_PIXELS", safe.width * safe.height)
    with pytest.raises(AnswerError) as caught:
        images.validate_image_batch([safe, safe])
    assert caught.value.code == "answer_images_pixels_exceeded"


def test_private_original_never_cleanup_or_reencode(tmp_path):
    safe = images.validate_image(picture("JPEG"), "image/jpeg", source_name=r"..\..\evil.jpg")
    recognition_id, evidence_id = "1" * 32, "2" * 32
    relative = images.save_original(tmp_path, recognition_id, evidence_id, safe)
    path = tmp_path / relative
    assert relative == f"private/answers/{recognition_id}/{evidence_id}.jpg"
    assert path.read_bytes() == safe.data
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert safe.source_name == "evil.jpg"
    with pytest.raises(FileExistsError):
        images.save_original(tmp_path, recognition_id, evidence_id, replace(safe, data=b"other"))
    assert path.read_bytes() == safe.data
    other = tmp_path / "unrelated.txt"
    other.write_text("keep")
    images.remove_created_original(tmp_path, recognition_id, evidence_id, ".jpg")
    assert not path.exists() and other.read_text() == "keep"


@pytest.mark.parametrize("recognition_id,evidence_id", [("../escape", "2" * 32), ("1" * 32, "../../escape"), ("1" * 33, "2" * 32)])
def test_path_traversal_rejected(tmp_path, recognition_id, evidence_id):
    safe = images.validate_image(picture(), "image/png")
    with pytest.raises(AnswerError):
        images.save_original(tmp_path, recognition_id, evidence_id, safe)
    assert not list(tmp_path.iterdir())


def test_symlink_private_component_rejected(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "private").symlink_to(outside, target_is_directory=True)
    safe = images.validate_image(picture(), "image/png")
    with pytest.raises(AnswerError) as caught:
        images.save_original(tmp_path, "1" * 32, "2" * 32, safe)
    assert caught.value.code == "unsafe_answer_evidence_path" and not list(outside.iterdir())
