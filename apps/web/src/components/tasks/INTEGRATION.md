# F1 第二轮交付：typed 默认适配器，待 B2/B3 集成回归

## 上传（由 Layout owner mount，不在 F1 修改 Layout）

```tsx
// Layout 内、QueryClientProvider 与 Router 下、仅老师角色，mount 一次。
<UploadDialogHost />
// Jobs 默认 gateway/formatters 已接线，并与 Host 使用同一懒构造 singleton Queue。
<Jobs />
```

`getDefaultUploadQueue()` 不发起 HTTP，在模块生命周期内返回同一实例，sessionStorage 只保存回执/元信息。若注入自定义 Queue，须稳定构造一次，并同时传 `Host.queue` 与 `Jobs.uploadQueue`；不要在 render 中 `new UploadQueue(...)`。本轮没有修改 Layout/router。

- `components/upload/index.ts` 导出 `UploadExamDialog`、`UploadDialogHost`、`UploadQueue`、`UploadMachine`、`UploadBatchReceipts`、`getDefaultUploadQueue`。
- `UploadExamDialog({ open, controller, onClose, onNewBatch?, maxFileBytes?, persistenceError? })`。
- `openUploadDialog({ operationId?, clientBatchId?, newBatch? })` 发出 `robustor:open-upload`；无参数优先恢复尚未提交/失败的批次。
- `controller.submit(fileClientIds?)`：单次确认发送所有目标 PDF；并发确认共用 promise；成功项不再上传；重试先查询回执，查询不可用时不重放字节。
- 逐文件请求全部 settled 即通知 Host 跳 `/jobs?operation=...`，在 `completeBatch` 结束之前即可导航，不等待 AI。
- 关闭弹窗不取消上传。成功后释放 File；失败 File 留在内存。sessionStorage 只保存文件元信息、稳定客户端 ID 和真实回执，刷新后补传需重选原 PDF；不把本地回执冒充后台任务状态。

`api/queries/uploads.ts` 已提供 `createUploadGateway()` / `defaultUploadGateway`，JSON API 经共享 `apiFetch`；逐文件经 `apiUrl` + `getAuthHeaders` + `sendMultipartWithProgress<T>`，不复制 Basic 凭据逻辑。XHR 只报告真实 `upload.progress` 字节数，HTTP 2xx 且 received DTO 关联校验通过才成功。浏览器自己设置 multipart boundary。XHR 错误通过共享 ApiError 脱敏，不能展示验证输入/原始 JSON/凭据。

Host 收到新成功回执及 files-settled 时使统一 tasks Query 失效；最后文件尚未提交完时，已接收任务也可及时出现。关闭和路由切换不 abort 字节上传、不释放失败 File；仅真实成功回执后释放成功 File。

### M0 DTO 接线依赖

只使用主 Agent 生成的 `api/types.ts`，没有手写第二套 Upload DTO。

| UploadGateway 接口 | M0 API / DTO 映射 |
|---|---|
| `createBatch` | `POST /uploads/batches`：`UploadBatchCreateIn.client_idempotency_key`、`files[].file_client_id/source_name/size_bytes`；`UploadBatchOut.operation_id` |
| `uploadFile` | multipart `POST /uploads/batches/{id}/files`，含 `file_client_id`；解码 `UploadItemOut`，仅 `received` 且对应 operation/file 与非空 document/job ID 成为成功回执 |
| `findReceipt` | `GET /operations/{id}` 的 `OperationOut.upload_items`；`null` 只能表示服务器明确未接收，不可将网络错误/无法解析当成未接收 |
| `completeBatch` | `POST .../complete` 的 `UploadBatchCompleteIn.failed_file_client_ids`；不把 `receiptUncertain` 项伪装成已确认失败，不覆盖服务器已接收项 |

B2 还需集成确认逐文件 form 字段、幂等收件与 complete 的权威结果规则；adapter 测试使用 mock HTTP/fake XHR，没有发起真实 API 或 AI。收尾响应必须为对应 operation 且 `submission_complete=true`，其后台任务仍可 running，不需要 AI 完成。`ingest.ts` 的旧上传 hook 只做兼容，已改为共享鉴权 apiFetch；新 UI 不使用它。

## 任务中心

`pages/Jobs.tsx` 接受 `JobsProps { gateway?, formatters?, slots?, uploadQueue? }`，默认使用 `defaultTaskGateway`、共享时区 `defaultTaskFormatters` 和稳定默认 Queue，不再永久显示“API 待接通”。API 404/503/网络错误有明确错误/重载态，不用旧三个 API 或示例任务补位。本轮仍不能声称后端闭环/真实 AI 已验收。

- `components/tasks/index.ts` 导出 `TaskCenterView`、`TaskCard`、`TaskDetailPanel`、`TaskActionDialog` 与 UI viewmodels。
- `TaskCenterView` 接受 server-backed `TaskPageView`、受控 filters、实际动作 callbacks、共享 formatter；不自行制造任务或计数。
- `api/queries/tasks.ts` 提供 `createTaskGateway/defaultTaskGateway`、`taskCardView/taskPageView/taskDetailView`、`readOperation`，均直接使用生成 DTO。`useTasks/useTaskDetail/useTaskAction` 支持注入，活跃数据可见时 2.5s、隐藏时 15s；terminal 且没有实际活跃子任务时停轮询；详情按选中任务懒加载；取消不乐观写为 cancelled。
- cancel/retry 返回真实 TaskOut；retry 只发送 M0 `failed_units_only`、`acknowledge_possible_charge`、稳定 `client_idempotency_key`。中断任务以及 API 明确返回 possible-charge 拒绝时，必须勾选收费不确定性确认。重试接收新 operation/job 回执后刷新/展示新执行，不重放成功文件。
- `groupTaskCards` 按 root operation / operation 分组；无 operation 的历史任务各自独立。手动重试的新 Operation 通过真实 `root_operation_id` 归原批次。
- TaskListOut 是平铺任务分页：本页终态计数明确标“当前页”；排队/运行全局计数仅来自真实 `pools`。同批次可能跨页，没有假装加载全量。
- progress 直接起于服务器 `estimate.display_progress`；同 run 单调，run 变化重置；running/cancel_requested 上限 98%、queued 0%；unknown 不提供数字；只有 succeeded 是 100%；其他终态不画成功条。
- elapsed 使用本轮执行开始/结束与 `server_now` 时钟锚点，不用页面打开时间或 queued 时间充当执行耗时。已知 current run 的 null 时间不借旧 run 时间；无服务端 clock 时不把本地时钟冒充 server_now。时区解析/日期范围/格式化均使用共享 `utils/time.ts`。
- 当前 B3 FilterSpec 支持单值 `job_status`、operation_id、start/end。单个状态和 GMT+8 日期转换后的 UTC 半开区间走服务器分页；未指定日期默认近 7 个业务日，operation scope 不限日期。状态组/类型/文件名暂为明确标注的“仅当前页”筛选，保留服务器原总数，不声称全量筛选或静默扫全库。待 B3 扩展查询契约后才能升级为全量筛选。
- 完成草稿提取卡直接 `/review/{document_id}`；旧 `/upload?ingest/selective=` 仅跳任务详情，不再有另一份校验/发布逻辑。

### F3 唯一共用组件插槽

```ts
type TaskObservationScope = {
  jobId: string
  operationId?: string
  documentId?: string
  includeDescendants: true
  poll: boolean
}
type TaskDetailSlots = {
  events?: (scope: TaskObservationScope) => ReactNode
  requests?: (scope: TaskObservationScope) => ReactNode
}
```

只在对应 tab 活跃时调用插槽。F3 的 TaskRequests / EventLogViewer 用此 scope 适配，不在 F1 复制表格/日志组件。parent 已结束但 typed children_summary 仍有活跃后代时，poll 仍为 true，不能漏掉子任务实际请求。

任务请求默认应以 `jobId + includeDescendants` 为查询范围。`operationId/documentId` 可供导航上下文使用，但不要盲目同时作为默认请求过滤条件：那会截掉历史 operation 或文档关联前的真实请求。具体组件 props 转换由 Integrator/F3 接线。

### 已冻结的 B3 展示字段 / 待真实回归

读取 `TaskOut.detail.queue_position/extracted_problem_count/publication_status/review_ready/root_operation_id`；缺失或格式错误保持 null，不靠文件大小、stage、legacy progress、旧 status/analysis_source 生成真实计数或猜 readiness。沿用 B3 已有 `detail.server_now/timing_known/work_units_known`，未知历史事实不呈现为测量零值。remaining queued 含 wait + processing，running 为剩余 execution。B2/B3 真实路由/worker 尚待 Integrator 接入后回归；当前没有真实后端/AI 验收结论。

## 测试 / 所有权

组件、query-port 和 typed-adapter 测试使用明确生成类型 fixtures / mock fetch / fake XHR，没有真实 API/AI。仅改 `pages/Jobs.tsx/Upload.tsx`、`components/upload/**/tasks/**` 与 `api/queries/tasks.ts/uploads.ts/ingest.ts` 及相应 tests；未改 Layout/router/tokens/client/time/types/其他页面/后端。M0/UI 基础/Console 修复同步文件不属于 F1 交付。`apps/web/node_modules` 为临时依赖软链接，不能带入补丁。`ProblemExtractor.tsx` 未修改。
