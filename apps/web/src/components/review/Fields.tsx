import type { AnalysisMistakeOut, AnalysisStepOut } from '../../api/queries/workflow'
import { Button } from '../../ui/Button'

export function TextField({ label, value, onChange, multiline = false, rows = 3 }: {
  label: string; value: string; onChange: (value: string) => void; multiline?: boolean; rows?: number
}) {
  return <label className="wb-field">
    <span>{label}</span>
    {multiline ? <textarea className="input wb-math-input" aria-label={label} value={value} rows={rows} spellCheck={false} onChange={(event) => onChange(event.target.value)} />
      : <input className="input" aria-label={label} value={value} onChange={(event) => onChange(event.target.value)} />}
  </label>
}

export function StringItemsEditor({ label, value = [], onChange, multiline = false }: {
  label: string; value?: string[]; onChange: (value: string[]) => void; multiline?: boolean
}) {
  const update = (index: number, text: string) => onChange(value.map((item, position) => position === index ? text : item))
  return <div className="wb-item-list">
    {value.map((item, index) => <div key={index} className="wb-item-row">
      {multiline ? <textarea className="input wb-math-input" rows={2} value={item} aria-label={`${label} ${index + 1}`} onChange={(event) => update(index, event.target.value)} />
        : <input className="input" value={item} aria-label={`${label} ${index + 1}`} onChange={(event) => update(index, event.target.value)} />}
      <Button type="button" size="sm" variant="ghost" aria-label={`移除${label} ${index + 1}`} onClick={() => onChange(value.filter((_, position) => position !== index))}>移除</Button>
    </div>)}
    <Button type="button" size="sm" variant="ghost" onClick={() => onChange([...value, ''])}>添加{label}</Button>
  </div>
}

export function StepsEditor({ label, value = [], onChange }: {
  label: string; value?: (AnalysisStepOut | string)[]; onChange: (value: (AnalysisStepOut | string)[]) => void
}) {
  const change = (index: number, field: 'content' | 'reason', text: string) => onChange(value.map((item, position) => {
    if (position !== index) return item
    if (typeof item === 'string' && field === 'content') return text
    return { ...(typeof item === 'string' ? { step: null, content: item, reason: '' } : item), [field]: text }
  }))
  return <div className="wb-item-list">
    {value.map((item, index) => <div key={index} className="wb-array-item">
      <TextField label={`${label} ${index + 1} 内容`} value={typeof item === 'string' ? item : item.content} multiline onChange={(text) => change(index, 'content', text)} />
      <TextField label={`${label} ${index + 1} 依据`} value={typeof item === 'string' ? '' : item.reason} onChange={(text) => change(index, 'reason', text)} />
      <Button type="button" size="sm" variant="ghost" onClick={() => onChange(value.filter((_, position) => position !== index))}>移除第 {index + 1} 步</Button>
    </div>)}
    <Button type="button" size="sm" variant="ghost" onClick={() => onChange([...value, { step: value.length + 1, content: '', reason: '' }])}>添加步骤</Button>
  </div>
}

export function MistakesEditor({ label, value = [], onChange }: {
  label: string; value?: (AnalysisMistakeOut | string)[]; onChange: (value: (AnalysisMistakeOut | string)[]) => void
}) {
  const change = (index: number, field: 'error' | 'reason', text: string) => onChange(value.map((item, position) => {
    if (position !== index) return item
    if (typeof item === 'string' && field === 'error') return text
    return { ...(typeof item === 'string' ? { error: item, reason: '' } : item), [field]: text }
  }))
  return <div className="wb-item-list">
    {value.map((item, index) => <div key={index} className="wb-array-item">
      <TextField label={`${label} ${index + 1} 描述`} value={typeof item === 'string' ? item : item.error} multiline onChange={(text) => change(index, 'error', text)} />
      <TextField label={`${label} ${index + 1} 原因`} value={typeof item === 'string' ? '' : item.reason} onChange={(text) => change(index, 'reason', text)} />
      <Button type="button" size="sm" variant="ghost" onClick={() => onChange(value.filter((_, position) => position !== index))}>移除易错点 {index + 1}</Button>
    </div>)}
    <Button type="button" size="sm" variant="ghost" onClick={() => onChange([...value, { error: '', reason: '' }])}>添加易错点</Button>
  </div>
}
