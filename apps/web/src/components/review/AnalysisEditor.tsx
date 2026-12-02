import type { AnalysisFieldsOut, WorkflowProblemOut } from '../../api/queries/workflow'
import Latex from '../common/Latex'
import { AnalysisFieldsViewer } from '../exam/AnalysisViewer'
import { analysisPath, canGeneratePath } from '../exam/locks'
import { contentParts, emptyAnalysis, partTitle } from '../exam/model'
import { EditorBlock } from './EditorBlock'
import { MistakesEditor, StepsEditor, StringItemsEditor, TextField } from './Fields'
import { PartPanel } from './PartPanel'

export type AnalysisEditorProps = {
  problem: WorkflowProblemOut
  onEdit: (path: string, value: unknown) => void
  onLock: (path: string, locked: boolean) => void
  onGenerate?: (path: string) => void
  disabled?: boolean
  lockDisabled?: boolean
}

function FieldsEditor({ problem, fields, partId, titlePrefix = '', onEdit, onLock, onGenerate, disabled, lockDisabled }: AnalysisEditorProps & {
  fields: AnalysisFieldsOut; partId?: string; titlePrefix?: string
}) {
  const path = (field: string) => analysisPath(field, partId)
  const title = (label: string) => `${titlePrefix}${label}`
  const common = { meta: problem.field_meta, onLock, onGenerate, disabled, lockDisabled }
  const thinking = fields.thinking
  const difficulty = fields.difficulty
   const derivedAnswer = !partId ? Boolean(problem.content?.parts?.length)
     : Boolean(contentParts(problem.content).find((part) => part.part_id === partId)?.parts?.length)
  return <>
    <EditorBlock {...common} onGenerate={canGeneratePath(problem, path('answer')) ? onGenerate : undefined} title={title('答案')} path={path('answer')} preview={<Latex value={fields.answer} mixed block />} description={derivedAnswer ? '整题答案是小问答案的派生汇总；请编辑下面各小问的答案。模块 Lock 仍保护全部答案。' : undefined}>
      {derivedAnswer ? <Latex value={fields.answer} mixed block /> : <TextField label={title('答案')} value={fields.answer} multiline rows={3} onChange={(value) => onEdit(path('answer'), value)} />}
    </EditorBlock>
    <EditorBlock {...common} title={title('解题步骤')} path={path('steps')} preview={<AnalysisFieldsViewer fields={{ ...emptyAnalysis(), steps: fields.steps }} />}>
      <StepsEditor label={title('步骤')} value={fields.steps} onChange={(value) => onEdit(path('steps'), value)} />
    </EditorBlock>
    <EditorBlock {...common} title={title('解题思路')} path={path('thinking')} preview={<AnalysisFieldsViewer fields={{ ...emptyAnalysis(), thinking }} />}>
      {typeof thinking === 'string' ? <TextField label={title('解题思路')} value={thinking} multiline onChange={(value) => onEdit(path('thinking'), value)} /> : <>
        <TextField label={title('题型')} value={thinking?.problem_type ?? ''} onChange={(value) => onEdit(path('thinking.problem_type'), value)} />
        <TextField label={title('解题方法')} value={thinking?.method ?? ''} onChange={(value) => onEdit(path('thinking.method'), value)} />
        <TextField label={title('突破点')} value={thinking?.breakthrough ?? ''} multiline onChange={(value) => onEdit(path('thinking.breakthrough'), value)} />
        <StringItemsEditor label={title('关键条件')} value={thinking?.key_conditions} onChange={(value) => onEdit(path('thinking.key_conditions'), value)} />
      </>}
    </EditorBlock>
    <EditorBlock {...common} title={title('直接知识点')} path={path('knowledge.direct')}>
      <StringItemsEditor label={title('直接知识点')} value={fields.knowledge?.direct} onChange={(value) => onEdit(path('knowledge.direct'), value)} />
    </EditorBlock>
    <EditorBlock {...common} title={title('前置知识')} path={path('knowledge.prerequisites')}>
      <StringItemsEditor label={title('前置知识')} value={fields.knowledge?.prerequisites} onChange={(value) => onEdit(path('knowledge.prerequisites'), value)} />
    </EditorBlock>
    <EditorBlock {...common} title={title('方法')} path={path('methods')}>
      <StringItemsEditor label={title('方法')} value={fields.methods} onChange={(value) => onEdit(path('methods'), value)} />
    </EditorBlock>
    <EditorBlock {...common} title={title('易错点')} path={path('mistakes')} preview={<AnalysisFieldsViewer fields={{ ...emptyAnalysis(), mistakes: fields.mistakes }} />}>
      <MistakesEditor label={title('易错点')} value={fields.mistakes} onChange={(value) => onEdit(path('mistakes'), value)} />
    </EditorBlock>
    <EditorBlock {...common} title={title('难度')} path={path('difficulty')}>
      {typeof difficulty === 'string' ? <TextField label={title('难度')} value={difficulty} onChange={(value) => onEdit(path('difficulty'), value)} /> : <>
        <label className="wb-field"><span>{title('难度等级')}</span><select className="input" aria-label={title('难度等级')} value={difficulty?.level ?? ''} onChange={(event) => onEdit(path('difficulty.level'), event.target.value)}>
          <option value="">未标注</option><option value="easy">简单</option><option value="medium">中等</option><option value="hard">困难</option>
          {difficulty?.level && !['easy', 'medium', 'hard'].includes(difficulty.level) && <option value={difficulty.level}>{difficulty.level}</option>}
        </select></label>
        <TextField label={title('难度依据')} value={difficulty?.reason ?? ''} multiline onChange={(value) => onEdit(path('difficulty.reason'), value)} />
      </>}
    </EditorBlock>
    {!partId && <EditorBlock {...common} onGenerate={undefined} title="信心指数" path="confidence" description="仅作为复核提示；未知不当作 0，不阻止发布。">
      <label className="wb-field"><span>信心指数（0–1）</span><input className="input" type="number" aria-label="信心指数" min={0} max={1} step="0.01" value={fields.confidence ?? ''} onChange={(event) => {
        const value = event.target.value
        onEdit('confidence', value === '' ? null : Number(value))
      }} /></label>
    </EditorBlock>}
    {partId && fields.confidence != null && <div className="wb-hint">小问信心指数：{Math.round(fields.confidence * 100)}%</div>}
  </>
}

export function AnalysisEditor(props: AnalysisEditorProps) {
  const analysis = props.problem.analysis ?? emptyAnalysis()
  return <div className="wb-editor-section">
    <h3>答案与解析</h3>
    <FieldsEditor {...props} fields={analysis} />
    {contentParts(props.problem.content).map((part, index) => <PartPanel key={part.part_id} id={part.part_id} initialOpen={index === 0} title={<>{partTitle(part, index)} · 答案与解析 <span className="wb-hint"> · ID：{part.part_id}</span></>}>
      {() => <FieldsEditor {...props} fields={analysis.parts?.find((value) => value.part_id === part.part_id) ?? emptyAnalysis()} partId={part.part_id} titlePrefix={`${partTitle(part, index)} `} />}
    </PartPanel>)}
  </div>
}
