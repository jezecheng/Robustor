# Robustor

智能错题本系统：上传试卷 PDF → AI 自动识别科目 → 提取题目 → 标记错题 → 深度分析（解题思路、知识点、易错点）→ 生成 Anki 卡片。

> 当前是原型：在设置页配置 AI Key 后启用 VLM 识别与分析功能。

## 功能

| 页面 | 路径 | 说明 |
|---|---|---|
| 上传资料 | `/upload` | 上传试卷 PDF，AI 自动识别科目并提取题目，支持实时日志显示 |
| 任务队列 | `/jobs` | 查看所有任务状态、进度、Token 消耗，支持母子任务展开 |
| 题库 | `/library` | 浏览所有已导入的题目 |
| 错题本 | `/problems` | 按状态/知识点筛选错题 |
| 题目详情 | `/problems/:problemId` | 题干、AI 分析（解题思路、知识点、易错点）、标准答案 |
| 知识图谱 | `/knowledge` | 11 个学科的知识点与先修关系浏览 |
| 薄弱点分析 | `/analysis` | 知识点/方法维度的错题统计 |
| Anki 导出 | `/export` | 将错题导出为 Anki 卡片 |
| AI 用量 | `/ai-usage` | Token 消耗统计、按日/月汇总、详细调用记录 |
| 设置 | `/settings` | AI Provider 配置（Base URL / 模型 / Key） |

## 技术栈

- 后端：FastAPI + SQLAlchemy 2 + SQLite（`apps/api`）
- 前端：React 18 + Vite + TanStack Query（`apps/web`）
- 没有 alembic：启动时执行 `PRAGMA table_info` 检查并按需 `ALTER TABLE`，配合幂等种子与图谱导入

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

AI Key 也可以只走环境变量（`VLM_*`）；数据库中的配置优先，页面保存后下一个任务即生效。

## 工作流程

### V2 指定错题模式（推荐）

1. **上传试卷**：支持 PDF、PNG、JPG 格式
2. **AI 自动识别**：
   - 自动识别科目（数学/物理/化学）
   - 提取所有题目文字（OCR）
   - 去除彩色手写痕迹（保护印刷图形）
3. **标记错题**：用户在干净的预览图上标记哪些是错题，可截图添加配图
4. **快速导入**：只导入标记的错题
5. **后台深度分析**：并行分析每道错题（4 并发），生成：
   - 解题思路与步骤
   - 相关知识点
   - 易错点提示
   - Token 用量统计

### 任务管理

- **母子任务结构**：一次导入 = 1 个母任务 + N 个分析子任务
- **实时日志**：提取和导入过程中动态显示处理日志
- **Token 统计**：每个任务显示输入/输出 Token 消耗
- **级联删除**：删除母任务时可选择同时删除关联的子任务和题目

## 知识图谱

- 数据位于 `taxonomy/`，启动时幂等导入：**4221 个知识点 / 6681 条先修边 / 11 个学科**
- 页面 `/knowledge` 支持学科切换、章节筛选

## AI 用量统计

- 页面 `/ai-usage` 提供完整的 Token 消耗统计
- 支持按日/月汇总查看
- 显示输入/输出/缓存/推理 Token 明细
- 每个任务在任务队列中也显示 Token 消耗

## 目录结构

```
apps/api/     FastAPI 应用、流水线、测试
apps/web/     React 前端
data/         运行时数据（SQLite、上传与页面图，不入库）
docs/         设计文档
scripts/      开发与演示脚本
taxonomy/     知识图谱数据（来自第三方，CC BY-NC 4.0，见下）
```

## 许可与第三方引用

- 本仓库**代码**以 MIT 许可发布，见 [LICENSE](LICENSE)。
- `taxonomy/` 目录下的知识点与先修边数据来自 [cn-math-taxonomy](https://github.com/xiaoyang111222/cn-math-taxonomy)，采用 **CC BY-NC 4.0（署名-非商业性使用）**，许可证全文见 `taxonomy/LICENSE`。
- 因此**整个仓库不能直接用于商业产品或商业服务**。如需商用，请删除 `taxonomy/` 目录并替换为自建或已获商业授权的数据。
- 主要运行时依赖及其许可、数据的修改说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- 模型中转服务（如火山方舟等 OpenAI 兼容接口）由使用者自行配置，遵循对应服务商条款，本仓库不包含任何模型权重。
