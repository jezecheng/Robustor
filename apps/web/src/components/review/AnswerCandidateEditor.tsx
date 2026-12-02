import { useEffect, useState } from 'react'
import type { RecognitionApplyItemIn, RecognitionCandidateOut, RecognitionOut } from '../../api/queries/answers'
import type { WorkflowProblemOut } from '../../api/queries/workflow'
import { Button } from '../../ui/Button'
import Latex from '../common/Latex'
import { ProtectedImage } from '../exam/ProtectedAsset'
import { affectedLockedPaths, analysisPath, fieldLabel } from '../exam/locks'
import { contentParts, partTitle, problemTitle, resourcePath } from '../exam/model'
import { TextField } from './Fields'

/** UI decision, not a wire DTO. Edited-value application awaits B1/M0 agreement. */
export type AnswerCandidateDecision = {
  binding: Pick<RecognitionApplyItemIn, 'candidate_id' | 'problem_id' | 'part_id' | 'expected_revision'>
  editedLatex: string
  confirmedLockedPaths: string[]
}

function CandidateRow({ candidate, index, problem, editableLatexSupported, onApply, onDirtyChange }: {
  candidate: RecognitionCandidateOut; index: number; problem: WorkflowProblemOut
  editableLatexSupported?: boolean; onApply?: (decision: AnswerCandidateDecision) => Promise<void>; onDirtyChange: (id: string, dirty: boolean) => void
}) {
  const original = candidate.answer_latex || candidate.answer_text
  const [latex, setLatex] = useState(original)
  const [target, setTarget] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [lockedConfirmed, setLockedConfirmed] = useState(false)
  const [pending, setPending] = useState(false)
  const [applied, setApplied] = useState(candidate.match_status === 'applied')
  const [error, setError] = useState('')
  useEffect(() => { if (candidate.match_status === 'applied') setApplied(true) }, [candidate.match_status])
  const path = target && target !== 'root' ? analysisPath('answer', target) : 'answer'
  const locked = affectedLockedPaths(problem.field_meta, [path])
  const edited = latex !== original
  const stale = candidate.match_status === 'stale' || candidate.content_revision != null && candidate.content_revision !== problem.content_revision
  const dirty = !applied && Boolean(edited || target || confirmed)
  useEffect(() => { onDirtyChange(candidate.candidate_id, dirty); return () => onDirtyChange(candidate.candidate_id, false) }, [candidate.candidate_id, dirty, onDirtyChange])
  const canApply = Boolean(onApply && problem.capabilities?.can_edit && target && confirmed && latex.trim() && !stale && (!edited || editableLatexSupported) && (!locked.length || lockedConfirmed) && !pending && !applied)
  const apply = async () => {
    if (!onApply || !canApply) return
    setPending(true); setError('')
    try {
      await onApply({ binding: { candidate_id: candidate.candidate_id, problem_id: problem.id, part_id: target === 'root' ? null : target, expected_revision: problem.revision }, editedLatex: latex, confirmedLockedPaths: locked })
      setApplied(true)
    } catch (failure) { setError(failure instanceof Error ? failure.message : '应用失败；编辑输入保留') }
    finally { setPending(false) }
  }
  return <section className="wb-block" data-candidate-id={candidate.candidate_id}>
    <h4>OCR 候选 {index + 1}{candidate.number && ` · 识别题号 ${candidate.number}`}</h4>
    <div className="wb-hint">{candidate.match_status === 'ambiguous' ? '题号存在歧义：必须人工绑定稳定 ID' : `匹配状态：${candidate.match_status}`} · 信心指数 {candidate.confidence == null ? '—' : `${Math.round(candidate.confidence * 100)}%`}</div>
    {candidate.note && <div className="wb-hint">识别说明：{candidate.note}</div>}
    <fieldset className="wb-fields" disabled={pending || applied || !problem.capabilities?.can_edit}>
      <TextField label={`OCR 候选 ${index + 1} LaTeX`} value={latex} multiline rows={4} onChange={setLatex} />
      <div className="wb-preview"><Latex value={latex} mixed block /></div>
      <label className="wb-field"><span>绑定目标：{problemTitle(problem)} · ID {problem.id}</span><select className="input" value={target} aria-label={`OCR 候选 ${index + 1} 绑定目标`} onChange={(event) => { setTarget(event.target.value); setConfirmed(false); setLockedConfirmed(false) }}>
        <option value="">请选择稳定目标（不按题号自动绑定）</option>
        {!problem.content?.parts?.length && <option value="root">整题答案 · {problem.id}</option>}
        {contentParts(problem.content).filter((part) => !part.parts?.length).map((part, position) => <option key={part.part_id} value={part.part_id}>{partTitle(part, position)} · ID {part.part_id}</option>)}
      </select></label>
      <label className="exam-checkbox"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />我已核对原图、候选文本与此稳定题目 / 小问 ID。</label>
      {!!locked.length && <label className="exam-checkbox"><input type="checkbox" checked={lockedConfirmed} onChange={(event) => setLockedConfirmed(event.target.checked)} />确认人工修改 {locked.map(fieldLabel).join('、')}；Lock 保留。</label>}
    </fieldset>
    {stale && <div className="wb-lock-note">候选依据的题目内容已过期，禁止直接覆盖当前答案；需重新识别或手工核对。</div>}
    {edited && !editableLatexSupported && <div className="wb-lock-note">当前严格 apply DTO 未提供编辑后 LaTeX 字段。请将校正文本复制到人工答案编辑；不会丢弃校正后偷偷应用原候选。</div>}
    {!onApply && <div className="wb-hint">候选应用接口尚待接线；此组件不假装已保存或已调用后端。</div>}
    <Button size="sm" variant="primary" disabled={!canApply} onClick={() => void apply()}>{applied ? '候选应用成功（仍是草稿）' : pending ? '应用中…' : '确认绑定并应用候选'}</Button>
    {error && <div role="alert" className="exam-error">{error}</div>}
  </section>
}

export function AnswerCandidateEditor({ recognition, problem, onApply, editableLatexSupported = false, onDirtyChange }: {
  recognition: RecognitionOut; problem: WorkflowProblemOut
  onApply?: (decision: AnswerCandidateDecision) => Promise<void>; editableLatexSupported?: boolean; onDirtyChange: (id: string, dirty: boolean) => void
}) {
  return <section className="wb-editor-section" aria-label="图片答案候选绑定">
    <h3>图片答案：原图、OCR 候选与稳定绑定</h3>
    <div className="wb-hint">答案证据独立保存，不会变成题干配图。识别不自动覆盖答案；跳过后续 AI 校验不代表 OCR 免费。</div>
    {recognition.evidence?.map((evidence) => <ProtectedImage key={evidence.id} path={resourcePath(evidence.asset_id, evidence.image_url)} alt={`答案原图：${evidence.source_name || evidence.id}`} caption={evidence.source_name} />)}
    {recognition.notes && <p>{recognition.notes}</p>}
    {recognition.error && <div role="alert" className="exam-error">{recognition.error}</div>}
    {recognition.candidates?.map((candidate, index) => <CandidateRow key={candidate.candidate_id} candidate={candidate} index={index} problem={problem} onApply={onApply} editableLatexSupported={editableLatexSupported} onDirtyChange={onDirtyChange} />)}
  </section>
}
