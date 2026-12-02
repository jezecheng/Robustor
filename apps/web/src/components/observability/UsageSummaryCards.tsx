import type { AiUsageTotals } from '../../api/queries/aiUsage'
import { formatDuration } from '../../utils/time'
import { formatCost, formatCount } from './format'
import './observability.css'

export function UsageSummaryCards({ totals, loading = false }: { totals?: AiUsageTotals; loading?: boolean }) {
  return <div className="obs-summary-grid" aria-label="用量汇总" aria-busy={loading}>
    {loading && <span className="obs-sr-only" role="status">正在汇总 AI 用量…</span>}
    <section className="card obs-metric" aria-label="模型请求汇总"><h2>模型请求</h2><p className="obs-metric-main mono">{formatCount(totals?.request_count)}</p><ul>
      <li>覆盖 {formatCount(totals?.operation_count)} 次老师操作</li><li>真实 HTTP 尝试 {formatCount(totals?.http_attempt_count)} · 历史逻辑记录 {formatCount(totals?.legacy_logical_count)}</li>
      <li>成功 {formatCount(totals?.succeeded_count)} · 失败 {formatCount(totals?.failed_count)}</li>
      <li>平均耗时 {formatDuration(totals?.avg_latency_ms === null || totals?.avg_latency_ms === undefined ? null : totals.avg_latency_ms / 1000)}</li>
    </ul></section>
    <section className="card obs-metric" aria-label="总 Token 汇总"><h2>总 Token</h2><p className="obs-metric-main mono">{formatCount(totals?.total_tokens)}</p><ul>
      <li>输入 {formatCount(totals?.prompt_tokens)}</li><li>输出 {formatCount(totals?.completion_tokens)}</li>
      <li>用量未知 {formatCount(totals?.unknown_usage_count)} 条；仅累计已知用量</li>
    </ul></section>
    <section className="card obs-metric" aria-label="缓存与推理 Token 汇总"><h2>缓存 / 推理子集</h2><p className="obs-metric-main mono">{formatCount(totals?.cached_tokens)} / {formatCount(totals?.reasoning_tokens)}</p><ul>
      <li>缓存是输入的一部分</li><li>推理是输出的一部分</li><li>不额外叠加到总 Token 或费用</li>
    </ul></section>
    <section className="card obs-metric" aria-label="估算费用汇总"><h2>估算费用（按币种）</h2>
      {(totals?.costs?.length ?? 0) === 0 ? <p className="obs-metric-main mono">—</p> : <ul>{totals!.costs!.map((cost, index) => <li key={`${cost.currency}:${index}`}><strong className="obs-cost-line mono">{formatCost(cost.estimated_cost, cost.currency)}</strong><span>{cost.currency || '币种未知'} · 已定价 {formatCount(cost.priced_request_count)} / 未定价 {formatCount(cost.unpriced_request_count)}</span></li>)}</ul>}
      <p className="obs-secondary">已知价格部分的估算；未知价格 / 用量显示 —，不同币种不换汇或相加。</p>
    </section>
  </div>
}
