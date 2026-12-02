import { useState, type FormEvent } from 'react'
import { useAiPricing, useSaveAiPricing, type AiPricing, type AiPricingInput } from '../../api/queries/aiUsage'
import { formatDateTime } from '../../utils/time'
import { formatCount } from './format'
import { ObservationEmpty, ObservationError, ObservationLoading } from './ObservationState'
import { safeObservationText } from './redaction'
import './observability.css'

type Policy = 'included' | 'separate' | 'unknown'
export type PricingDraft = {
  providerId: string; providerName: string; model: string; currency: string
  input: string; output: string; cached: string; reasoning: string
  cachedPolicy: Policy; reasoningPolicy: Policy; notes: string; active: boolean
}

function rateText(value: string | number | null | undefined): string { return value === null || value === undefined ? '' : String(value) }
const POLICY_LABELS: Record<Policy, string> = { included: '包含在主费率中', separate: '子集单独费率（替换主费率）', unknown: '计费规则未知' }

export function pricingDraft(pricing?: AiPricing): PricingDraft {
  return {
    providerId: pricing?.provider_id ?? '', providerName: pricing?.provider_name ?? '',
    model: pricing?.model ?? '', currency: pricing?.currency ?? 'CNY',
    input: rateText(pricing?.input_per_million), output: rateText(pricing?.output_per_million),
    cached: rateText(pricing?.cached_input_per_million), reasoning: rateText(pricing?.reasoning_output_per_million),
    cachedPolicy: pricing?.billing_policy?.cached_input ?? 'unknown', reasoningPolicy: pricing?.billing_policy?.reasoning_output ?? 'unknown',
    notes: pricing?.billing_policy?.notes ?? '', active: pricing?.is_active ?? true,
  }
}

function decimalRate(value: string, name: string): string | null {
  const text = value.trim()
  if (!text) return null
  if (!/^(?:\d+(?:\.\d+)?|\.\d+)$/.test(text) || !Number.isFinite(Number(text))) throw new RangeError(`${name}必须为非负有限数值；留空表示未知`)
  return text
}

export function pricingInput(draft: PricingDraft, pricing?: AiPricing): AiPricingInput {
  const model = draft.model.trim(), currency = draft.currency.trim().toUpperCase()
  if (!model || model.length > 128) throw new RangeError('请填写模型名称（最多 128 字）')
  if (!/^[A-Z]{3}$/.test(currency)) throw new RangeError('请填写明确的三位币种代码，例如 CNY / USD')
  if (!draft.providerId.trim() && !draft.providerName.trim()) throw new RangeError('请填写 Provider 名称或 ID，以免匹配错误的价格')
  return {
    provider_id: draft.providerId.trim() || null, provider_name: draft.providerName.trim(),
    model, currency, input_per_million: decimalRate(draft.input, '输入费率'),
    output_per_million: decimalRate(draft.output, '输出费率'),
    cached_input_per_million: decimalRate(draft.cached, '缓存费率'), reasoning_output_per_million: decimalRate(draft.reasoning, '推理费率'),
    billing_policy: { cached_input: draft.cachedPolicy, reasoning_output: draft.reasoningPolicy, notes: draft.notes.trim() || null },
    is_active: draft.active, expected_revision: pricing?.revision ?? null,
  }
}

export function PricingEditor({ pricing, pending = false, error, onSave, onCancel }: {
  pricing?: AiPricing; pending?: boolean; error?: unknown
  onSave: (input: AiPricingInput) => void; onCancel: () => void
}) {
  const [draft, setDraft] = useState(() => pricingDraft(pricing))
  const [validation, setValidation] = useState('')
  const change = <K extends keyof PricingDraft>(key: K, value: PricingDraft[K]) => setDraft((previous) => ({ ...previous, [key]: value }))
  function submit(event: FormEvent) {
    event.preventDefault()
    try { const input = pricingInput(draft, pricing); setValidation(''); onSave(input) }
    catch (issue) { setValidation(issue instanceof Error ? issue.message : '请核对价格配置') }
  }
  return <form className="obs-pricing-form" aria-label={pricing ? '编辑模型价格' : '新增模型价格'} onSubmit={submit} noValidate>
    <h3 className="card-title">{pricing ? `编辑价格 · 版本 ${pricing.revision}` : '新增模型价格'}</h3>
    <p className="obs-note">费率单位为每百万 Token；留空是未知，填写 0 才表示已确认免费。只影响后续请求，已有价格快照与历史费用不会重算。</p>
    <div className="obs-filter-grid">
      <label>Provider 名称<input className="input" value={draft.providerName} disabled={pending} onChange={(event) => change('providerName', event.target.value)} /></label>
      <label>Provider ID（可选）<input className="input" value={draft.providerId} disabled={pending} onChange={(event) => change('providerId', event.target.value)} /></label>
      <label>模型名称<input className="input" value={draft.model} maxLength={128} disabled={pending} onChange={(event) => change('model', event.target.value)} /></label>
      <label>币种代码<input className="input" value={draft.currency} maxLength={3} disabled={pending} onChange={(event) => change('currency', event.target.value.toUpperCase())} /></label>
    </div>
    <div className="obs-filter-grid">
      <label>输入 / 百万 Token<input className="input" inputMode="decimal" value={draft.input} disabled={pending} onChange={(event) => change('input', event.target.value)} placeholder="未知" /></label>
      <label>输出 / 百万 Token<input className="input" inputMode="decimal" value={draft.output} disabled={pending} onChange={(event) => change('output', event.target.value)} placeholder="未知" /></label>
      <label>缓存输入 / 百万 Token<input className="input" inputMode="decimal" value={draft.cached} disabled={pending} onChange={(event) => change('cached', event.target.value)} placeholder="未知" /></label>
      <label>推理输出 / 百万 Token<input className="input" inputMode="decimal" value={draft.reasoning} disabled={pending} onChange={(event) => change('reasoning', event.target.value)} placeholder="未知" /></label>
      <label>缓存计费规则<select className="input" value={draft.cachedPolicy} disabled={pending} onChange={(event) => change('cachedPolicy', event.target.value as Policy)}>{Object.entries(POLICY_LABELS).map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label>
      <label>推理计费规则<select className="input" value={draft.reasoningPolicy} disabled={pending} onChange={(event) => change('reasoningPolicy', event.target.value as Policy)}>{Object.entries(POLICY_LABELS).map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label>
    </div>
    <label>计费说明<textarea className="input" value={draft.notes} disabled={pending} onChange={(event) => change('notes', event.target.value)} /></label>
    <label className="obs-checkbox"><input type="checkbox" checked={draft.active} disabled={pending} onChange={(event) => change('active', event.target.checked)} />启用此价格配置</label>
    <p className="obs-notice">缓存包含在输入、推理包含在输出。“单独费率”是对子集替换费率，不是在完整输入 / 输出费用上再次相加；规则未知时费用可能无法估算。</p>
    {validation && <p className="obs-error" role="alert">{validation}</p>}
    {Boolean(error) && <ObservationError title="价格保存失败，本地输入已保留" error={error} />}
    <div className="obs-filter-actions"><button className="btn btn-secondary" type="button" onClick={onCancel} disabled={pending}>取消</button><button className="btn btn-primary" type="submit" disabled={pending}>{pending ? '保存中…' : '保存价格'}</button></div>
  </form>
}

/** Subcomponent only: the integrator mounts it in Settings. */
export function PricingSettings() {
  const [page, setPage] = useState(1)
  const [editing, setEditing] = useState<AiPricing | 'new' | null>(null)
  const [saved, setSaved] = useState(false)
  const query = useAiPricing(page, 20)
  const save = useSaveAiPricing()
  const pages = Math.max(1, Math.ceil((query.data?.total ?? 0) / 20))
  function edit(value: AiPricing | 'new') { save.reset(); setSaved(false); setEditing(value) }
  return <section className="card obs-stack">
    <header className="card-head obs-wrap"><div className="grow"><h2 className="card-title">模型价格与计费规则</h2><p className="card-sub">每次请求保存价格快照；未知价格不是免费，不同币种分别统计。</p></div><button className="btn btn-secondary btn-sm" type="button" disabled={query.isFetching} onClick={() => void query.refetch()}>重新读取</button><button className="btn btn-primary btn-sm" type="button" disabled={save.isPending} onClick={() => edit('new')}>新增价格</button></header>
    {query.isPending && <ObservationLoading>正在读取价格配置…</ObservationLoading>}
    {query.isError && <ObservationError title="价格配置读取失败" error={query.error} onRetry={() => void query.refetch()} />}
    {saved && <p className="obs-notice" role="status">价格已保存，仅用于后续请求；历史费用保持原快照。</p>}
    {query.data && (query.data.items?.length ?? 0) === 0 && <ObservationEmpty title="尚未配置模型价格">未定价请求的费用显示 —，不会默认为 0。</ObservationEmpty>}
    {(query.data?.items?.length ?? 0) > 0 && <div className="obs-table-scroll"><table className="obs-table"><thead><tr>{['Provider / 模型', '币种', '输入 / 输出', '缓存 / 推理', '计费规则', '状态 / 更新时间', '操作'].map((label) => <th key={label} scope="col">{label}</th>)}</tr></thead><tbody>{query.data!.items!.map((pricing) => <tr key={pricing.id}>
      <td>{safeObservationText(pricing.provider_name || pricing.provider_id || '—')}<small className="obs-secondary">{safeObservationText(pricing.model)}</small></td><td>{pricing.currency}</td><td>{rateText(pricing.input_per_million) || '—'} / {rateText(pricing.output_per_million) || '—'}</td><td>{rateText(pricing.cached_input_per_million) || '—'} / {rateText(pricing.reasoning_output_per_million) || '—'}</td>
      <td><small>缓存：{POLICY_LABELS[pricing.billing_policy?.cached_input ?? 'unknown']}</small><small className="obs-secondary">推理：{POLICY_LABELS[pricing.billing_policy?.reasoning_output ?? 'unknown']}</small></td><td>{pricing.is_active ? '启用' : '停用'}<small className="obs-secondary">{formatDateTime(pricing.updated_at)}</small></td><td><button className="btn btn-ghost btn-sm" type="button" disabled={save.isPending} onClick={() => edit(pricing)} aria-label={`编辑 ${pricing.model} 价格`}>编辑</button></td>
    </tr>)}</tbody></table></div>}
    <div className="obs-pagination"><span className="obs-note">第 {page} / {pages} 页 · 共 {formatCount(query.data?.total)} 条</span><button className="btn btn-secondary btn-sm" type="button" disabled={query.isFetching || page <= 1} onClick={() => setPage(page - 1)}>上一页</button><button className="btn btn-secondary btn-sm" type="button" disabled={query.isFetching || page >= pages} onClick={() => setPage(page + 1)}>下一页</button></div>
    {editing && <PricingEditor key={editing === 'new' ? 'new' : editing.id} pricing={editing === 'new' ? undefined : editing} pending={save.isPending} error={save.error}
      onCancel={() => { save.reset(); setEditing(null) }} onSave={(input) => save.mutate(input, { onSuccess: () => { setEditing(null); setSaved(true) } })} />}
  </section>
}
