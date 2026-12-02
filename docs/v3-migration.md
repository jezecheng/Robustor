# V3 显式历史盘点与回填

`scripts/migrate_v3.py` 是独立、离线维护 CLI，不导入 `app.db`、`app.main`、Worker 或 AI 服务。仅使用 Python 标准库、已有 SQLAlchemy 依赖与纯声明 `app.models`。不依赖 B1/B3，不修改 Prompt，不迁移/加密旧 Key，不启动应用。

## 使用

先在批准的临时库副本演练，**不要直接把示例替换成生产库执行**。

```bash
# 仓库根目录；--db 必填，不读取 RB_DB_PATH，也不创建不存在的库
python scripts/migrate_v3.py --db '/approved/temp/legacy-copy.sqlite'

# 等价的显式预览；JSON 只输出 stdout，脚本不创建报告文件
python scripts/migrate_v3.py --db '/approved/temp/legacy-copy.sqlite' --dry-run

# 审阅预览后，显式申请写入及备份
python scripts/migrate_v3.py --db '/approved/temp/legacy-copy.sqlite' \
  --apply --backup '/approved/temp/before-v3.sqlite' \
  --applied-by 'teacher-maintenance'
```

- 默认 `dry-run`，SQLite URI `mode=ro`，不补 Schema、不备份、不写业务/审计行、不写媒体或 Python 字节码缓存。`--backup` 在 dry-run 中也不会创建文件。
- `--apply` 才允许写入。未指定 `--backup` 时，在库旁创建带 UTC 时间与随机后缀的唯一备份；不创建缺失的父目录。
- 备份使用 `sqlite3.Connection.backup`，包含已提交 WAL 数据，执行 `quick_check`，记录 SHA-256，文件权限为 `0600`。任何已有目标（包括空文件、软/硬链接）或备份目标已有 sidecar 都拒绝覆盖。
- `--timeout` 控制 SQLite 锁等待/备份超时，默认 5 秒。退出码 `0` 表示预览/成功/已应用；`2` 表示路径、Schema、备份、事务或只读条件不满足。复核提醒不等于 CLI 失败，也不等于可发布。

### WAL 的严格只读限制

普通 `mode=ro` WAL 读连接仍可能修改 `-shm` 的读标记。为了兑现“字节及目录不变”，dry-run 遇到非空 `-wal` 或未恢复的 `-journal` **拒绝读取**，不会静默忽略已提交 WAL。

请停 API/Worker/其他写入者，由数据库 owner 验证并 checkpoint/recover，再重试。已 checkpoint 且无 WAL 帧的 WAL-mode 主库以 `mode=ro&immutable=1` 读取，避免生成新 sidecar；维护期间不要恢复并发写入。脚本不会替你执行 checkpoint/recovery。`--apply` 的 SQLite 备份已覆盖 WAL 场景，但仍应在停写窗口执行。

## 报告内容

- 原始题目 `confirmed/pending/draft/approved` 数量、无明确 V3 发布事实的旧 confirmed ID、标签审核数量（标签 `approved` 不代表试卷发布）。
- 明确 `Document.publication_status=published` 的文档及其依据；其余旧确认/来源 Job 的未知发布依据与老师复核清单。`published_at`、`reviewed_at`、旧 Job JSON/完成状态不能单独证明发布。
- 原文件、原页/清理页、题干配图、答案证据的**数据库已记录路径与 ID**、缺失原文件路径。不会凭 `source_name` 推断物理 PDF 路径，不读取或移动媒体文件。文件是否存在、旧公开 `/media` 暴露问题须单独验收。
- 用户错题关联 ID、是否存在笔记、标签/解析/reference/region/mark/review 关联计数，数据库 FK 与应用层悬空引用、软删除/合并记录、重复题号/来源键。
- 显式锁/显式解锁、拟添加的历史人工保护锁、多个 analysis、不可识别/冲突 parts、非法/重复键 JSON、缺失题干等复核项。
- 回填前后全表计数与主键摘要、拟修改的稳定 ID、Schema 增量与旧 Job 限制。stdout 不包含用户笔记正文、解答正文或 Key。

## 保守回填规则

### 发布与身份

1. **仅保留已经明确的 V3 `publication_status=published`**；原有 draft 保持 draft。缺失/空/旧不合法发布值默认 draft，并记下原值。
2. 不使用题龄/24h、旧 confirmed/approved、人工来源、审核时间或 Job done/review 推断“老师已发布”。无证据历史试卷由老师后续逐卷审核、确认与正式发布；本 CLI 没有发布参数。
3. 已知兼容 Problem 状态按 Document 镜像为 draft/confirmed；未知旧状态（包括删除标记）只报告并保留。不自动内容确认，不伪造确认版本或真实运行时间。
4. 仅空白 `source_key` 填 `legacy:<problem.id>`。题目/试卷/图片/解析/reference/用户关联 ID 不变；已有来源键、版本、时间、排序、软删除/合并、笔记及关联不变。不会删除、合并、重号或重建题目。

### 内容与 parts

- 空 `content_json` 回填完整原 `stem_latex`（旧渲染/生成的主输入，即使英语也是此列）；仅主题干为空时退到原 `stem_text`。不 trim、截短或按文本正则拆小问；两列原文同时保存在 `legacy_snapshot`。英语 plain、数学/物理 latex，已有明确 `text_mode` 原样使用。既有非空规范内容及未知字段保留。
- 仅显式 parts/sub_questions 列表中的对象可转换。既有有效 `part_id` 保留；缺 ID 且明确题号唯一时，用题目 ID + 题号生成确定性 UUID5，小问数组顺序不参与身份。只将纯数字常见中/英文括号视为相同标签，不做模糊题号或位置匹配。
- analysis 与 content 的小问按既有 ID/唯一明确标签匹配。仅有历史答案小问标签时，可建立对应身份记录，但**缺失小问题干不补造**，报告 `missing_part_stem`，不能因此宣称内容已确认。
- 重复标签/ID、分配 ID 冲突、无标签无 ID、不是对象数组、无法对应既有 content ID 等均保留原 parts，只报告待复核。多个 analysis 不选择“最新”或“最高置信”胜者、不删除/合并原记录。
- analysis 只做加法转换，保留未知顶层/嵌套字段、原 parts 与原 ID；可靠旧 `knowledge_points/thinking_path/common_mistakes` 仅在规范目标字段不存在时加别名，原键保留。修改过的 analysis 原始完整 `latex` 保存到 MigrationVersion 审计 preimage；备份也保留全部原文。
- 非法 JSON、重复 JSON 键、非有限数字、非对象 content/field_meta 不尝试“修复”。旧 `kind=ai` 继续只读兼容；不转换成新的 analysis 行，不重新生成或改写 reference/ProblemTag。

### 历史人工保护

旧 `analysis_source=manual` 无法精确判断每块是否由老师改过，因此对能可靠识别的**现存解答路径**（含只读旧 ai/reference 的兼容内容）补 `legacy_manual_protection=true` 历史锁，源为 `legacy_manual`。锁时间表示本次保护建立时间，不冒充旧编辑时间；缺稳定小问身份时使用对应根模块保护，不编造小问 ID。旧 ai 原文/parts 不改写、不晋升成 analysis，单独列出复核。

任何已有 metadata 路径（包括显式 `locked=false`、旧 true、未知兼容字段或部分 metadata）不覆盖；已有模块解锁不会被新补的小问历史锁间接抵消，也不会用新增根模块锁重新覆盖既有小问解锁。后一种情况报告 `history_module_lock_not_added`，由老师决定根字段保护，避免自相矛盾的锁。原有锁、来源与字段版本保留。

完整 M0 库有非 legacy 来源键、已提升版本/确认版本或已有规范内容的手工编辑，不仅凭 `manual` 重分类为历史锁；缺 metadata 的不确定来源报告给老师检查，不自动重锁。迁移版本已存在时所有内容/锁回填都不再执行，因此后续 V3 手工编辑、解锁不会被重复 apply 覆盖。

## 事务、审计与兼容性

1. 先成功创建一致性备份；之后才检查 Schema/迁移版本，获取 `BEGIN IMMEDIATE`，补明确 M0 增量及内容。
2. 对备份与锁定源库计算全 Schema/数据逻辑摘要；备份后任何并发改动均中止，不拿过期备份继续迁移。
3. 既有表主键/类型兼容性检查失败、缺未知基线列、版本 checksum 不同，均拒绝。仅支持 V2/M0 基线（或已有空 SQLite 文件）；不把不认识的旧 Schema 强行升级。
4. DDL、业务回填、`migration_version` 审计全部在**同一个显式事务**。校验每个旧列/行、索引/触发器/view/FK、关联与目标更新值。既有 FK 错误只盘点，不增加新错误；意外触发器改笔记/关联等会使全事务回滚。
5. 版本为 `v3-legacy-content-and-manual-protection-v1`，保存脚本 SHA-256、维护人、UTC 时间、备份信息、前后计数/ID 摘要、原 analysis/status preimage。已有 `v3-m0-additive-schema` 审计不覆盖。相同版本重复 apply 只产生另一个明确备份，不改任何库行；脚本改变后不可用旧版本静默重跑。
6. 后续新增的历史行不会被此已应用版本再扫写；需单独审核/新版本迁移，不能拿重复 apply 去重锁新 V3 编辑。
7. 事务失败保留**成功完成的备份**，返回错误与回滚状态；备份失败不迁移，清理的仅是本次独占创建的未完成备份。

### 旧 Job.document_id NOT NULL

**未实现也不提供隐式/可选重建**。报告原 NOT NULL 与 FK；所有旧值（包括空字符串）保留。本轮 Worker 先创建/关联 Document 再创建 Job 的方式可兼容旧约束，已在临时旧库验证。

若后续流程必须插入真正 NULL 的无文档任务，上线前需另行批准专门迁移，完整验证全部索引、触发器、引用该表的所有 FK 与所有数据，才可安全重建；不能仅把列声明改 nullable 当作数据库已经迁好。

## 离线测试与上线门禁

仅运行新增迁移测试，不运行旧 live integration：

```bash
# 从 apps/api 执行；$APPROVED_TMP 使用 harness 批准临时目录，且 RUN_DIR 为新路径
TMPDIR="$APPROVED_TMP" PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH="$WORKTREE/apps/api" "$ORIGINAL_VENV/bin/python" \
  -m pytest -q -p no:cacheprovider --basetemp="$RUN_DIR" tests/migrations
```

测试用临时 V2/M0/空库，禁网络，覆盖只读字节/目录不变、备份拒覆盖与 WAL、一致性检查、DDL/内容/审计失败回滚、重复 apply、显式 false/嵌套锁、V3 手工编辑、part ID/未知字段/冲突、用户笔记与全部关联保留。

上线前必须另外完成：

- 用户批准实际迁移对象、停写窗口、备份位置/保管（备份仍含旧 Key 与个人数据）、磁盘空间及恢复演练；全库摘要/验证会读取全库，超大库需实测内存与维护时长。
- 在真实库的批准**副本**先 dry-run/apply，核对所有 `manual_review` 与原图资产盘点；老师明确确认旧发布歧义、缺失小问题干、重复题号/analysis/悬空引用。CLI 通过不代表这些问题已修复或可发布。
- 核对新生命周期、已发布只读、草稿媒体权限与 Worker 关联 Document 的集成测试；本专项不实现产品路由/Worker/媒体鉴权。
- 回滚要停止所有写入，由 owner 显式还原获确认的一致性备份；不能让旧程序直接写新库忽略发布/锁。脚本不自动还原、不部署、不 commit/push，本次开发未操作任何真实 data。
