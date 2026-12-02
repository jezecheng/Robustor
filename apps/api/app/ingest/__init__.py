"""统一导入模块：合并 exam/queue.py 与 exam/selective_queue.py 的双流水线为单一入口。

模块结构：
- worker.py    主 Worker 循环框架
- queue.py     队列管理（enqueue, cancel_job, is_cancelled, get_queue_status）
- payload.py   Payload 存取（save_payload, read_payload, cleanup_payload）
- stages/      阶段实现
    - base.py      Stage 基类和协议
    - render.py    PDF → PNG
    - detect.py    科目识别
    - clean.py     去手写
    - extract.py   VLM 提取
    - draft.py     创建 Document/Problem
"""

from __future__ import annotations

from .queue import (
    cancel_job,
    clear_cancelled,
    enqueue,
    get_queue_status,
    is_cancelled,
)
from .payload import cleanup_payload, read_payload, save_payload
from .worker import resume_pending
from .queue import shutdown, start_workers

__all__ = [
    # 队列管理
    "enqueue",
    "cancel_job",
    "is_cancelled",
    "clear_cancelled",
    "get_queue_status",
    # Payload 存取
    "save_payload",
    "read_payload",
    "cleanup_payload",
    # Worker
    "resume_pending",
    "start_workers",
    "shutdown",
]
