# Robustor

智能错题本系统：上传试卷 PDF → AI 自动识别科目 → 提取题目 → 老师校验与发布 → 学生选题、笔记与复习。

---
**版本**: V3.0 (2026-12-02)  
**状态**: 老师制卷闭环、任务中心与 AI 用量追踪已实现

## V3 新增：老师制卷工作流

```
全局"上传试卷"按钮
  → 多 PDF 独立创建试卷，一次确认提交
  → 自动进入任务中心，显示队列、ETA、估算进度
  → 后台提取完成 → 校验台（草稿）
  → 核对题干、选项、题号、配图，保存并确认内容
  → 整卷/单题 AI 生成，或图片答案识别 + AI 校验
  → 分块编辑答案、解析、标签，显式 Lock 保护
  → 整卷发布 → 题库只读
  → 整卷退回 → 修改后再发布，保留 ID、答案、图片、锁与用户关联
```

### 核心特性

| 特性 | 说明 |
|---|---|
| **发布权威** | `Document.publication_status` 是唯一发布来源；已发布内容后端拒绝任何编辑 |
| **字段级 Lock** | 老师显式锁定答案/步骤/知识点等字段，AI 生成不会覆盖锁定内容 |
| **版本守卫** | 乐观锁 + 内容版本 + 字段版本，防止并发冲突和 AI 覆盖手工修改 |
| **逐次审计** | 每次 HTTP 模型请求独立记录，区分自动重试与手动重试，不漏计不重算 |
| **真实 ETA** | 基于历史样本和当前队列的排队/执行预估，未知时明确显示而非伪造 |
| **媒体保护** | 草稿原卷/配图/答案图片需鉴权访问，不再公开静态目录 |
| **软删除** | 合并/拆分/删除保留用户关联和历史记录，不级联清除错题笔记 |

### 新增 API

| 路径 | 说明 |
|---|---|
| `POST /uploads/batches` | 创建上传批次 |
| `POST /uploads/batches/{id}/files` | 逐个上传 PDF |
| `GET /workflow/documents` | 草稿/已发布列表 |
| `PATCH /workflow/problems/{id}/content` | 规范内容字段 PATCH |
| `PATCH /workflow/problems/{id}/analysis` | 规范解析字段 PATCH |
| `PUT /workflow/problems/{id}/locks` | 显式锁定/解锁字段 |
| `POST /workflow/documents/{id}/publish` | 整卷发布 |
| `POST /workflow/documents/{id}/withdraw` | 整卷退回 |
| `POST /workflow/documents/{id}/generate` | 整卷/选题 AI 生成 |
| `POST /answers/recognize` | 图片答案 OCR |
| `POST /answers/verify` | AI 校验答案 |
| `GET /tasks` | 统一任务列表 |
| `GET /ai-usage/summary` | 用量汇总 |
| `GET /ai-usage/requests` | 请求明细 |

### 新增页面

| 页面 | 路径 | 说明 |
|---|---|---|
| 任务中心 | `/jobs` | 操作/任务/子任务、队列、ETA、取消/重试 |
| 校验台 | `/review/:documentId` | 三栏编辑：原卷预览、题目目录、分块编辑 |
| 题库 | `/library` | 只读浏览已发布题目，整卷退回 |
| AI 用量 | `/ai-usage` | 筛选、汇总卡、请求表、调试下载 |

---

## 功能概览

| 页面 | 路径 | 说明 |
|---|---|---|
| 上传试卷 | 全局按钮 | 多 PDF 批量上传，自动进入任务中心 |
| 任务中心 | `/jobs` | 查看任务状态、进度、ETA、Token 消耗 |
| 校验台 | `/review/:documentId` | 草稿校验、编辑、Lock、AI 生成、发布 |
| 题库 | `/library` | 已发布题目浏览、导出、退回 |
| 我的错题 | `/problems` | 学生选题、笔记、复习 |
| 题目详情 | `/problems/:problemId` | 题干、解析、知识点、易错点 |
| 知识图谱 | `/knowledge` | 11 学科知识点与先修关系 |
| 薄弱点分析 | `/analysis` | 知识点/方法维度错题统计 |
| Anki 导出 | `/export` | 导出为 Anki 卡片 |
| AI 用量 | `/ai-usage` | Token 消耗、按日/月汇总、调用明细 |
| 设置 | `/settings` | AI Provider 配置 |

## 技术栈

- 后端：FastAPI + SQLAlchemy 2 + SQLite（`apps/api`）
- 前端：React 18 + Vite + TanStack Query（`apps/web`）
- 时区：UTC 存储，API 输出 ISO 8601 带 Z，前端固定 GMT+8 显示

## 快速开始

```bash
make install      # 建 venv、装后端与前端依赖
make seed         # 可选：写入演示数据
make dev          # API → http://localhost:8888/api/docs，Web → http://localhost:5173
make serve        # 单端口模式：构建前端后由 FastAPI 一起托管（默认 8888）
make test         # 后端 pytest + 前端 vitest
```

环境变量：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `RB_PORT` | `8888` | API / 单端口端口 |
| `RB_DATA_DIR` | `./data` | SQLite 与上传文件目录 |
| `RB_TAXONOMY_DIR` | `./taxonomy` | 知识图谱数据目录 |

AI Key 可通过环境变量（`VLM_*`）或设置页配置；数据库配置优先。

## 测试

```bash
# 后端（需配置隔离目录）
cd apps/api
RB_DATA_DIR=/tmp/robustor-test/data pytest -q

# 前端
cd apps/web
npm run test -- --run
npm run build
```

当前测试状态：
- 后端：833 passed, 23 skipped
- 前端：385 passed, 构建通过

## 目录结构

```
apps/
├── api/
│   ├── app/
│   │   ├── workflow/      # V3 发布/Lock/保存服务
│   │   ├── answers/       # 图片答案 OCR/校验
│   │   ├── tasks/         # 任务运行时/ETA
│   │   ├── observability/ # 审计/用量/调试
│   │   ├── ingest/        # 上传/提取
│   │   ├── exam/          # 原有学科 Prompt（冻结）
│   │   └── routes/        # HTTP 路由
│   └── tests/
└── web/
    └── src/
        ├── pages/         # 页面组件
        ├── components/    # 共享组件
        ├── api/           # 请求 hooks
        └── utils/         # 时间等工具
```

## 许可

MIT
