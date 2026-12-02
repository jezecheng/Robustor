# F3 首轮交接：UI / hooks / 离线 fixtures

本目录由 F3 唯一写入。首轮 UI、统一查询及离线测试已实现；**不等于 B3 真实 API 已验收**。未调用真实 AI、开发 API、真实数据库，未 commit / push。

## 共用插槽（F1）

```tsx
import { TaskRequests, EventLogViewer } from '../components/observability'

// 仅在面板打开时挂载；active 是任务活跃状态，不是面板可见状态。
<TaskRequests jobId={job.id} operationId={job.operation_id ?? undefined} active={isActive} />
<EventLogViewer jobId={job.id} active={isActive} />
```

- `TaskRequests({ jobId?: string, operationId?: string, active?: boolean })`：两个 ID 至少一个；同时传入则取交集。job 范围自动 `include_descendants=true`。分页默认 20 条，终态停止轮询，并在 active→false 时补读一次。无 ID 不请求 API。
- `EventLogViewer({ jobId: string, active?: boolean })`：统一 `/tasks/{id}/events`，按全局 event ID 去重、排序和计算新事件，在 Query 缓存保留历史。每批 200 条，剩余页有显式继续读取按钮。阅读历史时暂停跟随，不强制滚到底。聚合游标的最终 wire 参数待 B3 返回，不能用子 job 的 seq。
- `RequestTable`：接 `data?: AiRequestListOut`、`loading?`、`fetching?`、`placeholder?`、`error?`、`page/size/onPage/onSize/onRetry?`；内置懒加载 `RequestDetail` 和鉴权 ZIP。
- `PureRequestTable`：相同数据 props，加 `renderDetail?`、`onDownload?`、`downloadingId?`；可用于 fixtures，不会自行发请求。
- `RequestDetail({ requestId, active? })`：只有展开后才挂载并读详情。`RequestDetailContent({ request })` 为纯展示。
- `PricingSettings()`：子组件，主 Agent 在老师 Settings 中挂载；GET 分页、PUT 单条配置，带 `expected_revision`，冲突保留本地输入。不会重新估算旧记录。

## 查询契约

`apps/web/src/api/queries/aiUsage.ts`：

- `useAiUsageSummary(filters, bucket='day')`
- `useAiUsageRequests(filters, page=1, size=20, {enabled?, active?})`
- `useAiRequest(id, enabled=true)` / `useAiRequestDebug(id, enabled=true)`
- `useDownloadRequestDebug()`：`mutate(requestId)`，共享 `downloadApiFile`，无裸 API href。
- `useAiPricing(page=1, size=20)` / `useSaveAiPricing()`：`mutate(AiPricingIn)`。

过滤参数用生成 `AiUsageFilterSpec` 的 `Partial` 派生，不重造 DTO。所有卡、趋势和请求共享 `normalizeAiUsageFilters`；请求状态与 operation 状态独立。日期只通过共享 `utils/time` 转 GMT+8 首尾包含的 UTC 半开区间。切换过滤器清除旧占位记录，只保留同过滤器的翻页占位。

`apps/web/src/api/queries/logs.ts`：`useTaskEvents(jobId, active=false, limit=200)`。活跃轮询 2500ms，背景不轮询；权限错误不重试循环。
`useTaskEvents` 的 cache 游标已改为 `afterId`（最后实际收到的全局 event ID），不使用子任务 seq，也不根据服务端最新-ID提示跳过未读取的 backlog。当前保留 M0 wire 拼写 `after_seq`；B3 若改为 `after_id` 或增加聚合参数，须续轮按其实际 contract 对齐，不视此拼写为已验收。

F1 当前 slot scope 可直接接：`requests(scope) => <TaskRequests jobId={scope.jobId} operationId={scope.operationId} active={scope.poll} />`，`events(scope) => <EventLogViewer jobId={scope.jobId} active={scope.poll} />`。父请求组件已在统一 query 内包含 descendants；事件后端聚合范围与 global cursor 属 B3 续轮门禁。

所有请求、价格、事件类型来自主 Agent 同步的 `api/types.ts`。M0 未冻结 debug payload DTO，debug reader 返回 `unknown`，按脱敏只读 JSON 展示；待 B3 续轮确认实际响应。中文场景选项来自已知实际 scene 值及当前页；模型、Provider、试卷 ID 候选不是全库索引，页面已明确可直接填写精确值。

## 本轮更改范围

- `apps/web/src/pages/AiUsage.tsx`、`RequestDebug.tsx` 及两份页面测试。
- `apps/web/src/components/observability/**`（组件、局部布局 CSS、纯函数、fixtures 与组件测试）。
- `apps/web/src/api/queries/aiUsage.ts`、`logs.ts` 及两份 hook 测试。

主 Agent 同步的 types/time/client/tokens/Layout/基础后端不是 F3 交付文件；不要整树复制。没有修改 router 或 Settings；主 Agent 需注册老师路由 `/debug/requests/:requestId` 并 mount 价格组件。旧 Jobs 应换成上述插槽，不能把 nullable usage 强转为数字。

## 已运行命令与原始结果

以下均在本树 `apps/web` 执行，HTTP 全部由测试 `fetch` fixtures 截获：

```sh
npm run test -- --run src/components/observability src/api/queries/aiUsage.test.tsx src/api/queries/logs.test.tsx src/pages/AiUsage.test.tsx src/pages/RequestDebug.test.tsx
# Test Files 13 passed (13); Tests 53 passed (53)

./node_modules/.bin/tsc --noEmit --target ES2022 --lib ES2022,DOM,DOM.Iterable --module ESNext --moduleResolution bundler --jsx react-jsx --strict --skipLibCheck --types vitest/globals,vite/client src/pages/AiUsage.tsx src/pages/RequestDebug.tsx src/pages/AiUsage.test.tsx src/pages/RequestDebug.test.tsx src/api/queries/aiUsage.ts src/api/queries/logs.ts src/api/queries/aiUsage.test.tsx src/api/queries/logs.test.tsx src/components/observability/**/*.ts src/components/observability/**/*.tsx
# Exit 0，F3 与其真实共享依赖范围的 TS 检查。

./node_modules/.bin/vite build
# 2308 modules transformed; built in 2.80s（既有大 chunk 警告）。

npm run build
# Exit 2，剩余 7 项仅位于只读 pages/Jobs.tsx：items 可缺省、tokens/latency 可为 null。
```

以下命令分别以 `TZ=UTC`、`TZ=Asia/Shanghai`、`TZ=America/Los_Angeles` 执行，每次 **4 files / 19 tests passed**：

```sh
npm run test -- --run src/components/observability/usageFilters.test.ts src/components/observability/RequestTable.test.tsx src/components/observability/EventLogViewer.test.tsx src/pages/AiUsage.test.tsx
```

`git diff --check` 通过。上述仅是 UI/fixture/type/打包验证；B3 逐尝试记录、真实过滤/价格/事件响应、后端鉴权与 ZIP 内容安全仍待续轮集成验收。
