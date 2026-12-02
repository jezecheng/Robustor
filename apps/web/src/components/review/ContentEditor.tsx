import type { WorkflowProblemOut } from '../../api/queries/workflow'
import { Button } from '../../ui/Button'
import { ContentViewer } from '../exam/ContentViewer'
import { ContentPartViewer } from '../exam/ContentViewer'
import { contentParts, emptyContent, partTitle } from '../exam/model'
import { EditorBlock } from './EditorBlock'
import { StringItemsEditor, TextField } from './Fields'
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
    <EditorBlock {...common} title="题干" path="content.stem" preview={<ContentViewer content={{ ...content, options: [], parts: [] }} section={problem.section} />} description={`文本模式：${content.text_mode === 'plain' ? '纯文本（保留英语空号）' : 'LaTeX / 文本混排'}；修改后需要重新确认内容。`}>
      <TextField label="题干" value={content.stem} onChange={(value) => onEdit('content.stem', value)} multiline rows={6} />
    </EditorBlock>
    <EditorBlock {...common} title="选项" path="content.options" preview={<ContentViewer content={{ ...emptyContent(), stem: '', options: content.options, text_mode: content.text_mode }} />}>
      <StringItemsEditor label="选项" value={content.options} multiline onChange={(value) => onEdit('content.options', value)} />
    </EditorBlock>
    <div className="wb-two-fields">
      <EditorBlock {...common} title="文章标题" path="content.title"><TextField label="文章标题" value={content.title ?? ''} onChange={(value) => onEdit('content.title', value)} /></EditorBlock>
      <EditorBlock {...common} title="题组字母" path="content.letter"><TextField label="题组字母" value={content.letter ?? ''} onChange={(value) => onEdit('content.letter', value)} /></EditorBlock>
    </div>
    <EditorBlock {...common} title="小问结构" path="content.parts" description="小问使用稳定 ID 绑定。修改题号、题干或顺序不会替换已有 ID；删除需单独确认。">
      <Button type="button" size="sm" disabled title="现有 ContentPartPatchIn 只能更新已有 part_id；专用新增小问接口尚未实现，不发送假保存请求">添加小问（暂不支持）</Button>
      <div className="wb-hint">现有小问可按稳定 ID 编辑。新增小问需专用 DTO / 接口，当前不支持；不会在前端伪造已入库的新 ID。</div>
    </EditorBlock>
    {contentParts(content).map((part, index) => {
      const title = partTitle(part, index)
      const path = (field: string) => `parts/${part.part_id}/content.${field}`
      return <PartPanel key={part.part_id} id={part.part_id} initialOpen={index === 0} title={<>{title} · 内容 <span className="wb-hint">ID：{part.part_id}</span></>}>
        {() => <>
          <fieldset className="wb-fields" disabled={disabled}>
            <TextField label={`${title} 印刷题号`} value={part.number} onChange={(value) => onEdit(path('number'), value)} />
          </fieldset>
          <EditorBlock {...common} title={`${title} 题干`} path={path('stem')} preview={<ContentPartViewer part={part} index={index} textMode={content.text_mode} />}>
            <TextField label={`${title} 题干`} value={part.stem} onChange={(value) => onEdit(path('stem'), value)} multiline rows={4} />
          </EditorBlock>
          <EditorBlock {...common} title={`${title} 选项`} path={path('options')}>
            <StringItemsEditor label={`${title} 选项`} value={part.options} multiline onChange={(value) => onEdit(path('options'), value)} />
          </EditorBlock>
          <EditorBlock {...common} title={`${title} 标题`} path={path('title')}>
            <TextField label={`${title} 标题`} value={part.title ?? ''} onChange={(value) => onEdit(path('title'), value)} />
          </EditorBlock>
          <Button type="button" variant="ghost" size="sm" disabled={disabled} onClick={() => onRemovePart(part.part_id)}>移除此小问</Button>
        </>}
      </PartPanel>
    })}
  </div>
}
