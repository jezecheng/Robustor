import { useId, type FormEvent } from 'react'
import type { AiRequest } from '../../api/queries/aiUsage'
import { SUBJECT_LABELS } from '../../constants/subjects'
import { OPERATION_STATUS_LABELS, REQUEST_STATUS_LABELS, SCENE_LABELS, sceneLabel } from './format'
import { selectUsagePreset, USAGE_PRESETS, type UsageFilterDraft } from './usageFilters'
import './observability.css'

export type UsageFilterFormProps = {
  draft: UsageFilterDraft
  onChange: (draft: UsageFilterDraft) => void
  onApply: () => void
  onReset: () => void
  pendingChanges?: boolean
  error?: string
  requests?: AiRequest[]
}

export function UsageFilterForm({ draft, onChange, onApply, onReset, pendingChanges, error, requests = [] }: UsageFilterFormProps) {
  const id = useId()
  const scenes = [...new Set([...Object.keys(SCENE_LABELS), ...requests.map((request) => request.scene), draft.scene])].filter(Boolean)
  const models = [...new Set(requests.map((request) => request.model))].filter(Boolean)
  const providers = [...new Set(requests.map((request) => request.provider_name))].filter(Boolean)
  const documents = [...new Map(requests.filter((request) => request.document_id).map((request) => [request.document_id!, request.document_name || request.document_id!])).entries()]
  function submit(event: FormEvent) { event.preventDefault(); onApply() }
  const change = <K extends keyof UsageFilterDraft>(key: K, value: UsageFilterDraft[K]) => onChange({ ...draft, [key]: value })

  return <form className="card obs-filter" noValidate onSubmit={submit} aria-label="AI 用量筛选" aria-describedby={`${id}-basis`}>
    <div className="obs-filter-grid">
      <label>使用场景<select className="input" value={draft.scene} onChange={(event) => change('scene', event.target.value)}><option value="">全部场景</option>{scenes.map((scene) => <option key={scene} value={scene}>{sceneLabel(scene)}</option>)}</select></label>
      <label>科目<select className="input" value={draft.subject} onChange={(event) => change('subject', event.target.value)}><option value="">全部科目</option>{Object.entries(SUBJECT_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <label>试卷 ID<input className="input" type="text" list={`${id}-documents`} value={draft.documentId} onChange={(event) => change('documentId', event.target.value)} placeholder="全部试卷，可粘贴 ID" aria-describedby={`${id}-matching`} /></label>
      <datalist id={`${id}-documents`}>{documents.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</datalist>
    </div>
    <fieldset><legend>时间范围（GMT+8）</legend><div className="row-wrap">{USAGE_PRESETS.map((preset) => <button key={preset.value} className={`chip${draft.preset === preset.value ? ' active' : ''}`} type="button" aria-pressed={draft.preset === preset.value} onClick={() => onChange(selectUsagePreset(draft, preset.value))}>{preset.label}</button>)}</div></fieldset>
    <div className="obs-filter-grid">
      <label>开始日期（GMT+8）<input className="input" type="date" value={draft.startDate} disabled={draft.preset === 'all'} aria-invalid={Boolean(error)} onChange={(event) => onChange({ ...draft, preset: 'custom', startDate: event.target.value })} /></label>
      <label>结束日期（GMT+8，包含当天）<input className="input" type="date" value={draft.endDate} disabled={draft.preset === 'all'} aria-invalid={Boolean(error)} onChange={(event) => onChange({ ...draft, preset: 'custom', endDate: event.target.value })} /></label>
    </div>
    <details className="obs-filter-more"><summary>更多筛选：模型、Provider、请求与操作状态</summary><div className="obs-filter-grid">
      <label>模型<input className="input" type="text" list={`${id}-models`} value={draft.model} onChange={(event) => change('model', event.target.value)} placeholder="全部模型，精确名称" /></label>
      <datalist id={`${id}-models`}>{models.map((model) => <option key={model} value={model} />)}</datalist>
      <label>Provider 名称<input className="input" type="text" list={`${id}-providers`} value={draft.providerName} onChange={(event) => change('providerName', event.target.value)} placeholder="全部 Provider，精确名称" /></label>
      <datalist id={`${id}-providers`}>{providers.map((provider) => <option key={provider} value={provider} />)}</datalist>
      <label>请求状态<select className="input" value={draft.requestStatus} onChange={(event) => change('requestStatus', event.target.value as UsageFilterDraft['requestStatus'])}><option value="">全部请求状态</option>{Object.entries(REQUEST_STATUS_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <label>操作状态<select className="input" value={draft.operationStatus} onChange={(event) => change('operationStatus', event.target.value as UsageFilterDraft['operationStatus'])}><option value="">全部操作状态</option>{Object.entries(OPERATION_STATUS_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
    </div></details>
    <p id={`${id}-basis`} className="obs-note">按操作开始时间筛选，GMT+8 首尾日均包含；所选操作的晚到重试也会计入。请求状态同时作用于四卡与明细，操作状态单独筛选。</p>
    <p id={`${id}-matching`} className="obs-note">模型 / Provider 名称与试卷 ID 精确匹配；输入候选仅来自当前页记录，可直接填写其他值。筛选某卷只累计该卷请求，不包含同批其他试卷。</p>
    {error && <p className="obs-error" role="alert">{error}</p>}
    <div className="obs-filter-actions"><button className="btn btn-primary" type="submit">应用筛选</button><button className="btn btn-secondary" type="button" onClick={onReset}>重置</button><p className="obs-note" role="status">{pendingChanges ? '筛选已修改，应用后才更新统计与明细。' : '当前筛选已应用。'}</p></div>
  </form>
}
