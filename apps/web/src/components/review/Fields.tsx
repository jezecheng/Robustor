import { useEffect, useState } from 'react'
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

/** 解题思路 + 解题步骤 合并编辑器。整体一个 textarea，按行解析 `N. xxx` 格式。 */
export function MergedStepsEditor({ label, steps = [], thinking, onChangeSteps, onChangeThinking, revision }: {
  label: string
  steps?: (AnalysisStepOut | string)[]
  thinking?: { problem_type?: string; method?: string; breakthrough?: string; key_conditions?: string[] } | string | null
  onChangeSteps: (value: (AnalysisStepOut | string)[]) => void
  onChangeThinking?: (value: { problem_type?: string; method?: string; breakthrough?: string; key_conditions?: string[] } | string | null) => void
  /** 外部 revision 变化时重置内部 state（用于"放弃输入"等场景） */
  revision?: number
}) {
  const thinkingStr = typeof thinking === 'string'
    ? thinking
    : thinking
      ? [thinking.problem_type ? `题型：${thinking.problem_type}` : '',
         thinking.method ? `方法：${thinking.method}` : '',
         thinking.breakthrough ? `突破点：${thinking.breakthrough}` : ''].filter(Boolean).join('\n')
      : ''
  const stepsStr = steps.map((s, i) => `${i + 1}. ${typeof s === 'string' ? s : s.content}`).join('\n')
  const initial = [thinkingStr, stepsStr].filter(Boolean).join('\n\n')

  const [text, setText] = useState(initial)
  // revision 变化时重置（放弃输入/保存后父级 reset 场景）
  useEffect(() => { setText(initial) }, [revision])

  const save = () => {
    const sections = text.split(/\n\n+/)
    const head = sections[0] ?? ''
    const body = sections.slice(1).join('\n\n')

    // 解析思路
    if (onChangeThinking) {
      const lines = head.split('\n')
      const t: { problem_type?: string; method?: string; breakthrough?: string; key_conditions?: string[] } = { key_conditions: [] }
      let rest: string[] = []
      for (const line of lines) {
        const m = line.match(/^题型[：:]\s*(.+)/)
        if (m) { t.problem_type = m[1]; continue }
        const m2 = line.match(/^方法[：:]\s*(.+)/)
        if (m2) { t.method = m2[1]; continue }
        const m3 = line.match(/^突破点[：:]\s*(.+)/)
        if (m3) { t.breakthrough = m3[1]; continue }
        rest.push(line)
      }
      if (rest.length) t.key_conditions = rest
      onChangeThinking(t)
    }

    // 解析步骤
    const rawLines = body ? body.split('\n') : head.split('\n')
    const result: (AnalysisStepOut | string)[] = []
    let currentContent: string[] = []
    const flushStep = () => {
      if (currentContent.length) {
        result.push({ step: result.length + 1, content: currentContent.join(' ').trim(), reason: '' })
        currentContent = []
      }
    }
    for (const line of rawLines) {
      const m = line.match(/^(\d+)[.、)\]]\s*(.+)/)
      if (m) {
        flushStep()
        currentContent.push(m[2])
      } else if (line.trim()) {
        currentContent.push(line.trim())
      }
    }
    flushStep()
    if (result.length === 0 && steps.length === 0) return // 不保存空变化
    onChangeSteps(result)
  }

  return <div className="wb-block wb-merged-steps">
    <div className="wb-block-header"><h4>{label}</h4></div>
    <textarea
      className="input wb-math-input"
      rows={Math.max(6, steps.length + 3)}
      value={text}
      spellCheck={false}
      onChange={(e) => setText(e.target.value)}
      onBlur={save}
      placeholder={`题型：\n方法：\n突破点：\n\n1. 第一步说明\n2. 第二步说明\n3. ...`}
      style={{ lineHeight: 1.8 }}
    />
    <div className="wb-hint">整体编辑，自动按 `1. 2. 3.` 格式解析为步骤；题型/方法/突破点放在步骤前用空行分隔。失焦自动保存。</div>
  </div>
}

/** 根据难度等级返回色标签样式 */
export function difficultyLabelColor(level?: string) {
  switch (level) {
    case 'easy': return { cls: 'wbdiff-easy', label: '简单' }
    case 'medium': return { cls: 'wbdiff-medium', label: '中等' }
    case 'hard': return { cls: 'wbdiff-hard', label: '困难' }
    default: return { cls: 'wbdiff-none', label: '未标注' }
  }
}

/** 简化版：chip 显示 + 一键切换到多行编辑 */
export function ChipStringItems({ label, value = [], onChange }: {
  label: string; value?: string[]; onChange: (v: string[]) => void
}) {
  const [editing, setEditing] = useState(false)
  const text = value.join('\n')
  if (editing) {
    return <div className="wb-chip-edit">
      <textarea
        className="input wb-math-input"
        rows={Math.max(3, value.length + 1)}
        defaultValue={text}
        spellCheck={false}
        onBlur={(e) => {
          const lines = e.target.value.split('\n').map((s) => s.trim()).filter(Boolean)
          onChange(lines)
          setEditing(false)
        }}
        onKeyDown={(e) => {
          if (e.key === 'Escape') { e.currentTarget.blur(); setEditing(false) }
        }}
        autoFocus
        placeholder="每行一个标签，Enter 换行"
      />
    </div>
  }
  return <div className="wb-chips-row" role="button" tabIndex={0} onClick={() => setEditing(true)} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setEditing(true) } }} title={`点击编辑 ${label}`}>
    {value.length === 0 ? <span className="wb-chips-empty">点击编辑 {label}</span> : value.map((item, i) => <span key={i} className="tag" data-type={label.includes('方法') ? 'method' : 'knowledge'}>{item}</span>)}
  </div>
}

/** 简化版：易错点整体一个多行文本框，替代逐条 error+reason */
export function MistakesTextArea({ label, value = [], onChange }: {
  label: string; value?: (AnalysisMistakeOut | string)[]; onChange: (v: string[]) => void
}) {
  const text = value.map((item) => typeof item === 'string' ? item : `${item.error}${item.reason ? ` — ${item.reason}` : ''}`).join('\n')
  return <div className="wb-field">
    <span>{label}</span>
    <textarea
      className="input wb-math-input"
      rows={Math.max(3, value.length + 1)}
      defaultValue={text}
      spellCheck={false}
      onBlur={(e) => onChange(e.target.value.split('\n').map((s) => s.trim()).filter(Boolean))}
      placeholder="每行一条易错点"
    />
  </div>
}
