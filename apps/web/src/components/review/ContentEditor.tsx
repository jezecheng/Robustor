import type { WorkflowProblemOut } from '../../api/queries/workflow'
import { Button } from '../../ui/Button'
import { ContentViewer, ContentPartViewer } from '../exam/ContentViewer'
import { contentParts, emptyContent, partTitle } from '../exam/model'
import { EditorBlock } from './EditorBlock'
import { LatexField } from './LatexField'
import { TextField } from './Fields'
import { PartPanel } from './PartPanel'

export type ContentEditorProps = {
  problem: WorkflowProblemOut
  onEdit: (path: string, value: unknown) => void
  onLock: (path: string, locked: boolean) => void
  onRemovePart: (id: string) => void
  disabled?: boolean
  lockDisabled?: boolean
}

/** 检测题干是否含"如图""下图""图X"等需要附图的提示 */
function detectFigureHint(text: string): string[] {
  const re = /(如图|下图|见下|见图|图\s*\d+[甲乙丙abcd]?|图[甲乙丙abcd])/g
  return Array.from(new Set(text.match(re) ?? []))
}

export function ContentEditor({ problem, onEdit, onLock, onRemovePart, disabled, lockDisabled }: ContentEditorProps) {
  const content = problem.content ?? emptyContent()
  const common = { meta: problem.field_meta, onLock, disabled, lockDisabled }
  return <div className="wb-editor-section">
    <h3>题目内容</h3>

    {/* 扁行：大题名称 + 印刷题号 + 小 Lock */}
    <div className="wb-meta-row">
      <div className="wb-meta-chip">
        <label className="wb-meta-label">大题名称</label>
        <input className="input wb-meta-input" value={problem.section} onChange={(e) => onEdit('content.section', e.target.value)} disabled={disabled} />
        <Button size="sm" variant="ghost" disabled={disabled || lockDisabled} onClick={() => onLock('content.section', !Boolean(problem.field_meta?.['content.section']?.locked))}
          title="锁定大题名称">{Boolean(problem.field_meta?.['content.section']?.locked) ? '🔒' : '🔓'}</Button>
      </div>
      <div className="wb-meta-chip">
        <label className="wb-meta-label">印刷题号</label>
        <input className="input wb-meta-input" value={problem.number} onChange={(e) => onEdit('content.number', e.target.value)} disabled={disabled} />
        <Button size="sm" variant="ghost" disabled={disabled || lockDisabled} onClick={() => onLock('content.number', !Boolean(problem.field_meta?.['content.number']?.locked))}
          title="锁定印刷题号">{Boolean(problem.field_meta?.['content.number']?.locked) ? '🔒' : '🔓'}</Button>
      </div>
    </div>

    {/* 总题干 */}
    <EditorBlock {...common} title="题干（引导语）" path="content.stem" preview={<ContentViewer content={{ ...content, options: [], parts: [] }} section={problem.section} />} description="通常只有一两句引导语；具体问题放在各小问里。">
      <LatexField label="引导语文本" value={content.stem} onChange={(value) => onEdit('content.stem', value)} multiline rows={3} disabled={disabled} locked={Boolean(problem.field_meta?.['content.stem']?.locked)} placeholder="引导语文本通常只有 1–2 句" />
    </EditorBlock>

    <EditorBlock {...common} title="小问结构" path="content.parts" description="小问使用稳定 ID 绑定。修改题号、题干或顺序不会替换已有 ID；删除需单独确认。">
      <Button type="button" size="sm" disabled title="专用新增小问接口尚未实现">添加小问（暂不支持）</Button>
    </EditorBlock>

    {contentParts(content).map((part, index) => {
      const title = partTitle(part, index)
      const path = (field: string) => `parts/${part.part_id}/content.${field}`
      const figureHints = detectFigureHint(part.stem ?? '')
      const titleWithHint = (
        <span className="wb-part-title">
          <span>{title} · 题干</span>
          {figureHints.length > 0 && <span className="wb-figure-hint" title={`检测到附图提示：${figureHints.join('、')} · 点击可上传附图`} role="button" tabIndex={0}
            onClick={() => { const el = document.querySelector('input[name="figure_image"]') as HTMLInputElement | null; el?.click() }}>
            🖼 {figureHints.join('/')}
          </span>}
        </span>
      )
      return <PartPanel key={part.part_id} id={part.part_id} initialOpen={index === 0} title={titleWithHint}>
        {() => <>
          <fieldset className="wb-fields" disabled={disabled}>
            <TextField label={`题号`} value={part.number} onChange={(value) => onEdit(path('number'), value)} />
          </fieldset>
          <EditorBlock {...common} title="小问题干" path={path('stem')} preview={<ContentPartViewer part={part} index={index} textMode={content.text_mode} />}>
            <LatexField label="题干" value={part.stem} onChange={(value) => onEdit(path('stem'), value)} multiline rows={4} disabled={disabled} locked={Boolean(problem.field_meta?.[path('stem')]?.locked)} />
          </EditorBlock>
          <details className="wb-minor-fields"><summary>选项 / 标题 / 移除</summary>
            <EditorBlock {...common} title="选项" path={path('options')}>
              <div className="wb-field"><span>选项（空则此题无选项）</span>
                <div className="wb-hint wb-chip-edit" style={{ padding: '6px 10px', border: '1px dashed var(--line)', borderRadius: 'var(--radius-sm)' }}>
                  {(part.options ?? []).length === 0 ? '（无选项）' : (part.options ?? []).map((o, i) => <span key={i} style={{ marginRight: 6 }}>{o}</span>)}
                </div>
              </div>
            </EditorBlock>
            <Button type="button" variant="ghost" size="sm" disabled={disabled} onClick={() => onRemovePart(part.part_id)}>移除此小问</Button>
          </details>
        </>}
      </PartPanel>
    })}
  </div>
}
