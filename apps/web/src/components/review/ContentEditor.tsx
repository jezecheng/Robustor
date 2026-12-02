import type { WorkflowProblemOut } from '../../api/queries/workflow'
import { Button } from '../../ui/Button'
import { ContentViewer, ContentPartViewer } from '../exam/ContentViewer'
import { contentParts, emptyContent, partTitle } from '../exam/model'
import { EditorBlock } from './EditorBlock'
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

export function ContentEditor({ problem, onEdit, onLock, onRemovePart, disabled, lockDisabled }: ContentEditorProps) {
  const content = problem.content ?? emptyContent()
  const common = { meta: problem.field_meta, onLock, disabled, lockDisabled }
  return <div className="wb-editor-section">
    <h3>题目内容</h3>
    <div className="wb-two-fields">
      <EditorBlock {...common} title="大题名称" path="content.section"><TextField label="大题名称" value={problem.section} onChange={(value) => onEdit('content.section', value)} /></EditorBlock>
      <EditorBlock {...common} title="印刷题号" path="content.number"><TextField label="印刷题号" value={problem.number} onChange={(value) => onEdit('content.number', value)} /></EditorBlock>
    </div>
    {/* 总题干用浅色背景提示是引导语，不应包含具体小问 */}
    <EditorBlock {...common} title="题干（引导语）" path="content.stem" preview={<ContentViewer content={{ ...content, options: [], parts: [] }} section={problem.section} />} description="通常只有一两句引导语；具体问题放在各小问里。">
      <TextField label="引导语文本" value={content.stem} onChange={(value) => onEdit('content.stem', value)} multiline rows={3} />
    </EditorBlock>

    <EditorBlock {...common} title="小问结构" path="content.parts" description="小问使用稳定 ID 绑定。修改题号、题干或顺序不会替换已有 ID；删除需单独确认。">
      <Button type="button" size="sm" disabled title="专用新增小问接口尚未实现，不发送假保存请求">添加小问（暂不支持）</Button>
    </EditorBlock>
    {contentParts(content).map((part, index) => {
      const title = partTitle(part, index)
      const path = (field: string) => `parts/${part.part_id}/content.${field}`
      return <PartPanel key={part.part_id} id={part.part_id} initialOpen={index === 0} title={<>{title} · 题干</>}>
        {() => <>
          <fieldset className="wb-fields" disabled={disabled}>
            <TextField label={`题号`} value={part.number} onChange={(value) => onEdit(path('number'), value)} />
          </fieldset>
          <EditorBlock {...common} title="小问题干" path={path('stem')} preview={<ContentPartViewer part={part} index={index} textMode={content.text_mode} />}>
            <TextField label="题干" value={part.stem} onChange={(value) => onEdit(path('stem'), value)} multiline rows={4} />
          </EditorBlock>
          {/* 以下为次要字段，默认折叠 */}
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
