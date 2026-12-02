import type { AiUsageBucket, UsageBucket } from '../../api/queries/aiUsage'
import { formatCount } from './format'
import { ObservationEmpty } from './ObservationState'
import './observability.css'

/** Secondary, collapsed by default; cache/reasoning are never stacked again. */
export function UsageTrend({ series, bucket }: { series: AiUsageBucket[]; bucket: UsageBucket }) {
  const width = 960, height = 210, left = 56, bottom = 28, top = 12
  const chartWidth = width - left - 16, chartHeight = height - bottom - top
  const max = Math.max(1, ...series.map((point) => point.total_tokens ?? 0))
  const band = chartWidth / Math.max(1, series.length)
  const barWidth = Math.min(36, band * 0.7)
  const labelStep = Math.max(1, Math.ceil(series.length / 10))
  return <details className="card obs-trend"><summary>Token 趋势（{bucket === 'day' ? '按日' : '按月'}，次要视图）</summary><div className="obs-trend-body">
    <p className="obs-note">输入含缓存，输出含推理。未知用量用虚线标记，不画成 0；趋势与四卡、请求明细共用筛选。</p>
    {series.length === 0 ? <ObservationEmpty title="暂无趋势数据" /> : <>
      <div className="obs-table-scroll"><svg viewBox={`0 0 ${width} ${height}`} className="obs-chart" role="img" aria-label="输入与输出 Token 趋势，未知值为虚线标记">
        {[0, 0.5, 1].map((ratio) => <g key={ratio}><line className="obs-chart-grid" x1={left} x2={width - 16} y1={top + chartHeight * (1 - ratio)} y2={top + chartHeight * (1 - ratio)} /><text className="obs-chart-label" x={left - 8} y={top + chartHeight * (1 - ratio) + 4} textAnchor="end">{formatCount(Math.round(max * ratio))}</text></g>)}
        {series.map((point, index) => {
          const x = left + band * index + (band - barWidth) / 2
          const base = top + chartHeight
          const known = typeof point.total_tokens === 'number'
          const totalHeight = known ? point.total_tokens! / max * chartHeight : 0
          const splitKnown = typeof point.prompt_tokens === 'number' && typeof point.completion_tokens === 'number'
          const inputHeight = splitKnown ? Math.min(totalHeight, point.prompt_tokens! / max * chartHeight) : totalHeight
          const outputHeight = splitKnown ? Math.max(0, totalHeight - inputHeight) : 0
          const title = `${point.bucket}：总 Token ${formatCount(point.total_tokens)}，输入 ${formatCount(point.prompt_tokens)}，输出 ${formatCount(point.completion_tokens)}，用量未知 ${formatCount(point.unknown_usage_count)} 条`
          return <g key={point.bucket}><title>{title}</title>
            {known ? <><rect className="obs-chart-input" x={x} y={base - inputHeight} width={barWidth} height={inputHeight} /><rect className="obs-chart-output" x={x} y={base - totalHeight} width={barWidth} height={outputHeight} /></> : <rect className="obs-chart-unknown" x={x} y={base - 7} width={barWidth} height={7} />}
            {(index % labelStep === 0 || index === series.length - 1) && <text className="obs-chart-label" x={x + barWidth / 2} y={height - 8} textAnchor="middle">{bucket === 'month' ? point.bucket : point.bucket.slice(5)}</text>}
          </g>
        })}
      </svg></div>
      <details><summary>查看趋势数值</summary><div className="obs-table-scroll"><table className="obs-table"><thead><tr>{['GMT+8 日期', '请求记录', '总 Token', '输入', '输出', '缓存子集', '推理子集', '用量未知'].map((label) => <th key={label} scope="col">{label}</th>)}</tr></thead><tbody>{series.map((point) => <tr key={point.bucket}><td>{point.bucket}</td>{[point.request_count, point.total_tokens, point.prompt_tokens, point.completion_tokens, point.cached_tokens, point.reasoning_tokens, point.unknown_usage_count].map((value, index) => <td key={index}>{formatCount(value)}</td>)}</tr>)}</tbody></table></div></details>
    </>}
  </div></details>
}
