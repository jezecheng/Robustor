import { useEffect, useState } from 'react'
import type { ContentPatch, WorkflowDocumentOut } from '../../api/queries/workflow'
import { Button } from '../../ui/Button'
import { emptyContent } from '../exam/model'
import { ContentViewer } from '../exam/ContentViewer'
import { StringItemsEditor, TextField } from './Fields'
import { WorkbenchDialog } from './WorkbenchDialog'

export function CreateProblemDialog({ document, onCreate, onClose, onDirtyChange, pending, error }: {
  document: WorkflowDocumentOut; onCreate: (patch: ContentPatch) => void; onClose: () => void
  onDirtyChange: (dirty: boolean) => void; pending?: boolean; error?: string
}) {
  const [section, setSection] = useState('')
  const [number, setNumber] = useState('')
  const [stem, setStem] = useState('')
  const [options, setOptions] = useState<string[]>([])
  const [revision] = useState(document.revision)
  const dirty = Boolean(section || number || stem || options.length)
  useEffect(() => { onDirtyChange(dirty); return () => onDirtyChange(false) }, [dirty, onDirtyChange])
  const close = () => { if (!dirty || window.confirm('放弃未保存的漏题输入？')) onClose() }
  return <WorkbenchDialog title="补录漏题" onClose={close} busy={pending} footer={<>
    <Button variant="ghost" onClick={close} disabled={pending}>取消</Button>
    <Button variant="primary" onClick={() => onCreate({ expected_revision: revision, section, number, stem, options })} disabled={pending || !stem.trim()}>{pending ? '补录中…' : '保存为新草稿题'}</Button>
  </>}>
    <div className="wb-hint">服务端分配新稳定 ID；不会替换原题 ID、改动其他印刷题号、自动生成或发布。</div>
    <fieldset className="wb-fields" disabled={pending}>
      <TextField label="漏题大题名称" value={section} onChange={setSection} />
      <TextField label="漏题印刷题号" value={number} onChange={setNumber} />
      <TextField label="漏题题干" value={stem} multiline rows={5} onChange={setStem} />
      <StringItemsEditor label="漏题选项" value={options} multiline onChange={setOptions} />
    </fieldset>
    <ContentViewer content={{ ...emptyContent(), stem, options, text_mode: document.subject === 'english' ? 'plain' : 'latex' }} />
    {document.revision !== revision && <div className="wb-lock-note">试卷版本发生变化；提交时服务端将检查冲突。输入不会自动覆盖。</div>}
    {error && <div role="alert" className="exam-error">{error}</div>}
  </WorkbenchDialog>
}
