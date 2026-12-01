# Exam API 迁移分析

## 概述

本文档分析旧版 `/exam/extract` 和 `/exam/import-selected` API 到新版 `ingest` 统一导入模块的迁移路径。

## 1. `/exam/extract` → Ingest 流水线

### 旧 API

```python
POST /exam/extract
Content-Type: multipart/form-data

参数：
- file: UploadFile (单文件)
- subject: str = "" (可选，空字符串表示自动识别)

返回：
{
    "job_id": str,
    "source_name": str,
    "status": "queued"
}
```

### 新 API (Ingest)

```python
# 1. 保存 payload
from app.ingest import save_payload, enqueue

save_payload(
    job_id,
    files=[(file_name, file_data), ...],  # 支持多文件
    source_name=file_name,
    subject=subject,
    mode="full",  # 或 "wrong"
)

# 2. 创建 Job 并入队
job = Job(
    document_id="",
    job_kind="ingest",
    stage="render",
    status="queued",
)
enqueue(job.id)
```

### 参数映射

| 旧 API | 新 API (Ingest) | 说明 |
|--------|-----------------|------|
| `file` (单文件) | `files` (多文件列表) | 新 API 支持批量上传 |
| `subject` | `subject` | 保持不变 |
| - | `mode` | 新增：`"full"` / `"wrong"` |

### 返回值兼容性

旧 API 返回：
```json
{
    "job_id": "xxx",
    "source_name": "试卷.pdf",
    "status": "queued"
}
```

新 API 返回（需转换）：
```json
{
    "document_id": "doc_xxx",
    "job_id": "job_xxx",
    "files": [{"name": "试卷.pdf"}]
}
```

**转换方法**：
```python
def convert_ingest_response(new_response: dict, source_name: str) -> dict:
    return {
        "job_id": new_response["job_id"],
        "source_name": source_name,
        "status": "queued",
    }
```

### 处理流程差异

| 阶段 | 旧流程 (selective_queue) | 新流程 (ingest) |
|------|--------------------------|-----------------|
| 1 | 渲染 PDF | render (PDF → PNG) |
| 2 | - | detect (科目识别) |
| 3 | - | clean (去手写) |
| 4 | 提取题目文字 | extract (VLM 提取) |
| 5 | 保存到 Document/Problem | draft (创建记录) |

新流程增加了去手写清洗阶段，提取质量更高。

---

## 2. `/exam/import-selected` → Ingest Confirm

### 旧 API

```python
POST /exam/import-selected
Content-Type: application/json

参数 (ImportSelectedRequest):
{
    "job_id": str,              # extract 任务的 job_id
    "selected_numbers": [str],  # 选中的题号 (mode="wrong" 时必填)
    "figures": {                # 题目配图
        "大题||题号": ["path1.png", ...]
    },
    "problems": [dict],         # 前端拖拽合并后的题目列表
    "absorbed_numbers": [str],  # 被合并掉的题目标识
    "with_analysis": bool,      # 是否进行深度分析
    "mode": "paper" | "wrong"   # paper=整卷入库；wrong=错题标记
}

返回：
{
    "job_id": str,
    "source_name": str,
    "status": "queued" | "done"
}
```

### 新 API (Ingest Confirm)

新 API 需要在 ingest 流水线完成后调用确认接口：

```python
# 1. 读取 ingest 任务结果
from app.ingest.payload import read_meta

meta = read_meta(job_id)
document_id = meta.get("document_id")
problems = meta.get("problems", [])

# 2. 执行入库逻辑
if mode == "paper":
    _import_paper_problems(session, document_id, problems, figures, absorbed_numbers)
else:
    _mark_wrong_problems(session, document_id, selected_numbers, problems, figures)

# 3. 创建分析任务（可选）
if with_analysis:
    create_analysis_jobs(session, document_id, problem_ids, source_name)
```

### 参数映射

| 旧 API | 新 API | 说明 |
|--------|--------|------|
| `job_id` | `ingest_job_id` | 需验证是 ingest 类型任务 |
| `selected_numbers` | `selected_problems` | 可扩展为题目 ID |
| `figures` | `figures` | 保持不变 |
| `problems` | - | 由 ingest 流水线自动提取 |
| `absorbed_numbers` | `merged_problems` | 语义更清晰 |
| `with_analysis` | `with_analysis` | 保持不变 |
| `mode` | `mode` | 保持不变 |

### 返回值兼容性

两者返回格式相同，无需转换：
```json
{
    "job_id": "xxx",
    "source_name": "试卷.pdf",
    "status": "queued" | "done"
}
```

---

## 3. 迁移策略

### 阶段 1：添加兼容层 ✅

- [x] 在旧 API 添加 `[DEPRECATED]` 标记
- [x] 创建代理函数占位 (`_proxy_to_ingest_create`, `_proxy_to_ingest_confirm`)
- [x] 输出迁移分析文档

### 阶段 2：实现 Ingest 流水线 ✅

- [x] 实现 `app/ingest/` 模块
- [x] 实现 `routes/ingest.py` API 端点
- [x] 添加 `do_confirm()` 可复用确认逻辑

### 阶段 3：实现代理（已完成） ✅

**`_proxy_to_ingest_create`** (exam.py)：
- 将 `/exam/extract` 请求转发到 ingest 流水线
- 创建 `job_kind="ingest"` 的 Job
- 使用 `app.ingest.payload.save_payload()` 保存文件
- 使用 `app.ingest.enqueue()` 入队
- 返回兼容格式 `{job_id, source_name, status}`

**`_proxy_to_ingest_confirm`** (exam.py)：
- 将 `/exam/import-selected` 请求转发到 `do_confirm()`
- 根据 mode 转换 selected_numbers → selected_as_wrong
- 调用 `routes/ingest.do_confirm()` 执行入库
- 返回兼容格式 `{job_id, source_name, status}`

**流程控制**：
- `extract_problems()`: 使用 `use_new_ingest()` Feature Flag 决定流程
- `import_selected()`: 根据 `job.job_kind == "ingest"` 自动选择流程

### 阶段 4：前端适配（待完成）

1. 更新前端调用 `/exam/extract` → `/exam/ingest`
2. 适配新的返回格式
3. 更新进度轮询逻辑

### 阶段 5：移除旧代码（待完成）

1. 移除 `selective_queue.py`
2. 移除旧 API 端点
3. 清理测试代码

---

## 4. 注意事项

### 向后兼容

- 旧 API 返回格式必须保持不变
- Job 状态查询接口 (`/selective/jobs/{job_id}`) 需要同时支持旧任务和新任务
- 配图上传接口 (`/selective/jobs/{job_id}/figures`) 保持不变

### 数据迁移

- 进行中的旧任务：继续使用旧流程完成
- 新任务：走新流程
- 历史数据：无需迁移，Document/Problem 表结构不变

### 测试要点

1. 单文件 PDF 上传
2. 多页 PDF 提取
3. 图片文件提取
4. 科目自动识别
5. 整卷入库 (mode="paper")
6. 错题标记 (mode="wrong")
7. 配图上传
8. 题目合并 (absorbed_numbers)
9. 深度分析 (with_analysis)
10. 任务取消
