"""Ingest Payload 单元测试。

测试任务载荷的存储、读取、清理功能。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest


class TestPayloadDir:
    """payload_dir 函数测试。"""

    def test_returns_path_object(self):
        """测试返回 Path 对象。"""
        from app.ingest.payload import payload_dir

        result = payload_dir("test-job-id")
        assert isinstance(result, Path)

    def test_includes_job_id(self):
        """测试路径包含 job_id。"""
        from app.ingest.payload import payload_dir

        result = payload_dir("my-job-123")
        assert "my-job-123" in str(result)


class TestSavePayload:
    """save_payload 函数测试。"""

    def test_creates_directory(self):
        """测试创建目录。"""
        from app.ingest.payload import payload_dir, save_payload

        job_id = "test-save-payload-dir"

        try:
            save_payload(
                job_id,
                files=[("test.jpg", b"content")],
                source_name="test.jpg",
                subject="math",
            )
            assert payload_dir(job_id).exists()
        finally:
            shutil.rmtree(payload_dir(job_id), ignore_errors=True)

    def test_saves_files(self):
        """测试保存文件。"""
        from app.ingest.payload import payload_dir, save_payload

        job_id = "test-save-files"
        content = b"test file content"

        try:
            save_payload(
                job_id,
                files=[("image.jpg", content)],
                source_name="image.jpg",
                subject="math",
            )

            saved_file = payload_dir(job_id) / "file-001.jpg"
            assert saved_file.exists()
            assert saved_file.read_bytes() == content
        finally:
            shutil.rmtree(payload_dir(job_id), ignore_errors=True)

    def test_saves_meta_json(self):
        """测试保存 meta.json。"""
        from app.ingest.payload import payload_dir, save_payload

        job_id = "test-save-meta"

        try:
            save_payload(
                job_id,
                files=[("test.pdf", b"pdf content")],
                source_name="考试卷.pdf",
                subject="physics",
                mode="wrong",
            )

            meta_path = payload_dir(job_id) / "meta.json"
            assert meta_path.exists()

            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            assert meta["source_name"] == "考试卷.pdf"
            assert meta["subject"] == "physics"
            assert meta["mode"] == "wrong"
            assert "created_at" in meta
            assert len(meta["files"]) == 1
        finally:
            shutil.rmtree(payload_dir(job_id), ignore_errors=True)

    def test_saves_multiple_files(self):
        """测试保存多个文件。"""
        from app.ingest.payload import payload_dir, save_payload

        job_id = "test-save-multi"

        try:
            save_payload(
                job_id,
                files=[
                    ("page1.jpg", b"content1"),
                    ("page2.png", b"content2"),
                    ("page3.jpg", b"content3"),
                ],
                source_name="考试卷",
                subject="math",
            )

            folder = payload_dir(job_id)
            assert (folder / "file-001.jpg").exists()
            assert (folder / "file-002.png").exists()
            assert (folder / "file-003.jpg").exists()
        finally:
            shutil.rmtree(payload_dir(job_id), ignore_errors=True)


class TestReadPayload:
    """read_payload 函数测试。"""

    def test_reads_meta_and_files(self):
        """测试读取元数据和文件。"""
        from app.ingest.payload import payload_dir, read_payload, save_payload

        job_id = "test-read-payload"
        content = b"test content for reading"

        try:
            save_payload(
                job_id,
                files=[("test.jpg", content)],
                source_name="test.jpg",
                subject="math",
            )

            meta, files = read_payload(job_id)

            assert meta["source_name"] == "test.jpg"
            assert meta["subject"] == "math"
            assert len(files) == 1
            assert files[0]["name"] == "test.jpg"
            assert files[0]["data"] == content
        finally:
            shutil.rmtree(payload_dir(job_id), ignore_errors=True)

    def test_returns_empty_for_missing_job(self):
        """测试不存在的任务返回空。"""
        from app.ingest.payload import read_payload

        meta, files = read_payload("non-existent-job-id")

        assert meta == {}
        assert files == []


class TestReadMeta:
    """read_meta 函数测试。"""

    def test_reads_existing_meta(self):
        """测试读取已存在的元数据。"""
        from app.ingest.payload import payload_dir, read_meta, save_payload

        job_id = "test-read-meta"

        try:
            save_payload(
                job_id,
                files=[("test.jpg", b"content")],
                source_name="test.jpg",
                subject="chemistry",
            )

            meta = read_meta(job_id)
            assert meta["subject"] == "chemistry"
        finally:
            shutil.rmtree(payload_dir(job_id), ignore_errors=True)

    def test_returns_empty_for_missing_meta(self):
        """测试不存在的元数据返回空字典。"""
        from app.ingest.payload import read_meta

        meta = read_meta("non-existent-job-id")
        assert meta == {}


class TestUpdateMeta:
    """update_meta 函数测试。"""

    def test_updates_existing_meta(self):
        """测试更新已存在的元数据。"""
        from app.ingest.payload import payload_dir, read_meta, save_payload, update_meta

        job_id = "test-update-meta"

        try:
            save_payload(
                job_id,
                files=[("test.jpg", b"content")],
                source_name="test.jpg",
                subject="math",
            )

            update_meta(job_id, {"subject": "physics", "new_field": "value"})

            meta = read_meta(job_id)
            assert meta["subject"] == "physics"
            assert meta["new_field"] == "value"
            assert meta["source_name"] == "test.jpg"  # 原字段保留
        finally:
            shutil.rmtree(payload_dir(job_id), ignore_errors=True)


class TestCleanupPayload:
    """cleanup_payload 函数测试。"""

    def test_removes_files_keeps_meta(self):
        """测试删除文件但保留 meta.json。"""
        from app.ingest.payload import cleanup_payload, payload_dir, save_payload

        job_id = "test-cleanup"

        try:
            save_payload(
                job_id,
                files=[("test.jpg", b"content")],
                source_name="test.jpg",
                subject="math",
            )

            folder = payload_dir(job_id)
            assert (folder / "file-001.jpg").exists()

            cleanup_payload(job_id)

            assert not (folder / "file-001.jpg").exists()
            assert (folder / "meta.json").exists()
        finally:
            shutil.rmtree(payload_dir(job_id), ignore_errors=True)
