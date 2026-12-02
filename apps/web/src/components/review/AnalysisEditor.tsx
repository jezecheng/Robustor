import type { AnalysisFieldsOut, WorkflowProblemOut } from '../../api/queries/workflow'
import Latex from '../common/Latex'
import { analysisPath, canGeneratePath } from '../exam/locks'
import { contentParts, emptyAnalysis, partTitle } from '../exam/model'
import { EditorBlock } from './EditorBlock'
import { ChipStringItems, difficultyLabelColor, MergedStepsEditor, MistakesTextArea, TextField } from './Fields'
import { PartPanel } from './PartPanel'

export type AnalysisEditorProps = {
  problem: WorkflowProblemOut
  onEdit: (path: string, value: unknown) => void
  onLock: (path: string, locked: boolean) => void
  onGenerate?: (path: string) => void
  disabled?: boolean
  lockDisabled?: boolean
}

/** 大题级分析（仅保留派生汇总答案 + 整体难度 + 信心指数） */
function RootAnalysisEditor({ problem, fields, onEdit, onLock, onGenerate, disabled, lockDisabled }: AnalysisEditorProps & { fields: AnalysisFieldsOut }) {
  const common = { meta: problem.field_meta, onLock, onGenerate, disabled, lockDisabled }
  const path = (field: string) => analysisPath(field)
  const derivedAnswer = Boolean(problem.content?.parts?.length)
  const diff = fields.difficulty
  return <>
    <EditorBlock {...common} onGenerate={canGeneratePath(problem, path('answer')) ? onGenerate : undefined} title="整题答案（派生汇总）" path={path('answer')} description="整题答案是所有小问答案的汇总，只展示，不直接编辑。">
      {derivedAnswer
        ? <Latex value={fields.answer || '（需从小问答案汇总）'} mixed block />
        : <TextField label="答案" value={fields.answer} multiline rows={2} onChange={(v) => onEdit(path('answer'), v)} />}
    </EditorBlock>
    <div className="wb-two-fields">
      <EditorBlock {...common} title="整题难度" path={path('difficulty')}>
        <label className="wb-field">
          <span>难度等级</span>
          <select className="input" aria-label="难度等级" value={typeof diff === 'string' ? diff : diff?.level ?? ''} onChange={(event) => onEdit(path('difficulty.level'), event.target.value)}>
            <option value="">未标注</option>
            <option value="easy">简单</option>
            <option value="medium">中等</option>
            <option value="hard">困难</option>
          </select>
        </label>
      </EditorBlock>
      <EditorBlock {...common} title="信心指数" path="confidence" description="仅作为复核提示。">
        <label className="wb-field">
          <span>信心指数（0–1）</span>
          <input className="input" type="number" min={0} max={1} step="0.01" value={fields.confidence ?? ''} onChange={(e) => onEdit('confidence', e.target.value === '' ? null : Number(e.target.value))} />
        </label>
      </EditorBlock>
    </div>
  </>
}

/** 小问级分析：简化版，单屏能看完 */
function PartAnalysisEditor({ problem, partId, fields, onEdit, onLock, onGenerate, disabled, lockDisabled }: AnalysisEditorProps & { partId: string; fields: AnalysisFieldsOut }) {
  const common = { meta: problem.field_meta, onLock, disabled, lockDisabled }
  const path = (field: string) => analysisPath(field, partId)
  const thinking = fields.thinking && typeof fields.thinking !== 'string' ? fields.thinking : null

  return <div className="wb-part-analysis">
    <EditorBlock {...common} title="答案" path={path('answer')} onGenerate={canGeneratePath(problem, path('answer')) ? onGenerate : undefined}>
      <Latex value={fields.answer || '（未填写）'} mixed block />
    </EditorBlock>

    <MergedStepsEditor
      label="解题思路与步骤"
      steps={fields.steps}
      thinking={thinking}
      revision={problem.revision}
      onChangeSteps={(steps) => onEdit(path('steps'), steps)}
      onChangeThinking={(thinking) => onEdit(path('thinking'), thinking)}
    />

    <EditorBlock {...common} title="相关知识点" path={path('knowledge.direct')}>
      <ChipStringItems label="知识点" value={fields.knowledge?.direct ?? []} onChange={(v) => onEdit(path('knowledge.direct'), v)} />
    </EditorBlock>

    <EditorBlock {...common} title="相关方法" path={path('methods')}>
      <ChipStringItems label="方法" value={fields.methods ?? []} onChange={(v) => onEdit(path('methods'), v)} />
    </EditorBlock>

    <EditorBlock {...common} title="易错分析" path={path('mistakes')}>
      <MistakesTextArea label="易错点" value={fields.mistakes} onChange={(v) => onEdit(path('mistakes'), v)} />
    </EditorBlock>
  </div>
}

export function AnalysisEditor(props: AnalysisEditorProps) {
  const analysis = props.problem.analysis ?? emptyAnalysis()
  const rootDifficultyLevel = typeof analysis.difficulty === 'string' ? analysis.difficulty : analysis.difficulty?.level
  return <div className="wb-editor-section">
    <h3>答案与解析</h3>

    {/* 大题级精简展示 */}
    <RootAnalysisEditor {...props} fields={analysis} />

    {/* 各小问级简化分析 */}
    {contentParts(props.problem.content).map((part, index) => {
      const a = (part as any).analysis as any
      const level = typeof a?.difficulty === 'string' ? a.difficulty : a?.difficulty?.level
      const diffInfo = difficultyLabelColor(level)
      const title = (
        <span className="wb-part-title">
          <span className={`wb-diff-chip ${diffInfo.cls}`}>{diffInfo.label}</span>
          <span>{partTitle(part, index)} · 答案与解析</span>
        </span>
      )
      const partFields = analysis.parts?.find((v) => v.part_id === part.part_id) ?? emptyAnalysis()
      return <PartPanel key={part.part_id} id={part.part_id} initialOpen={index === 0} title={title}>
        {() => <PartAnalysisEditor {...props} partId={part.part_id} fields={partFields} />}
      </PartPanel>
    })}

    {rootDifficultyLevel && !contentParts(props.problem.content).length && (
      <div className="wb-hint">整题难度：{difficultyLabelColor(rootDifficultyLevel).label}</div>
    )}
  </div>
}
