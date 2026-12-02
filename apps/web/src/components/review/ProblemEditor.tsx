import { useCallback, useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import type { GenerateOut, WorkflowProblemOut } from '../../api/queries/workflow'
import { getWorkflowProblem, invalidateWorkflow, useWorkflowProblemActions } from '../../api/queries/workflow'
import { ApiError } from '../../api/client'
import { useAnswerActions, useAnswerRecognition } from '../../api/queries/answers'
import type { VerificationOut } from '../../api/queries/answers'
import { Button } from '../../ui/Button'
import { ProblemViewer } from '../exam/ProblemViewer'
import { affectedLockedPaths, fieldLabel } from '../exam/locks'
import { problemTitle } from '../exam/model'
import { AnalysisEditor } from './AnalysisEditor'
import { ContentEditor } from './ContentEditor'
import { ImagesEditor, readImageData } from './ImagesEditor'
import { ConflictDialog } from './ConflictDialog'
import { GenerationDialog } from './GenerationDialog'
import { GenerationStatus } from './GenerationStatus'
import { WorkbenchDialog } from './WorkbenchDialog'
import { VerificationPanel } from './VerificationPanel'
import { AnswerCandidateEditor } from './AnswerCandidateEditor'
import {
  acceptSavedDraft, analysisPatch, contentPatch, draftDirty, draftLockedPaths,
  draftProblem, editDraft, newDraft, rebaseDraft, removeDraftPart,
} from './draft'
import { uuid } from '../../utils/uuid'

export type ProblemEditorProps = {
  problem: WorkflowProblemOut
  onDirtyChange: (dirty: boolean) => void
  onSaved?: () => void
  /** Enable only after the separate answers backend/DTO contract is integrated. */
  answersEnabled?: boolean
}

export function ProblemEditor({ problem, onDirtyChange, onSaved, answersEnabled = false }: ProblemEditorProps) {
  const [draft, setDraft] = useState(() => newDraft(problem))
  const [imagesDirty, setImagesDirty] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  const [lockedConfirmation, setLockedConfirmation] = useState<string[] | null>(null)
  const [generationPaths, setGenerationPaths] = useState<string[] | null>(null)
  const [generation, setGeneration] = useState<GenerateOut | null>(null)
  const [preview, setPreview] = useState(false)
  const [verification, setVerification] = useState<VerificationOut | null>(null)
  const [verificationOperation, setVerificationOperation] = useState<GenerateOut | null>(null)
  const [verificationError, setVerificationError] = useState('')
  const [answerFiles, setAnswerFiles] = useState<File[]>([])
  const [recognitionId, setRecognitionId] = useState<string>()
  const [recognitionOperation, setRecognitionOperation] = useState<GenerateOut | null>(null)
  const [answerError, setAnswerError] = useState('')
  const [candidateDirty, setCandidateDirty] = useState(new Set<string>())
  const ocrKey = useRef(uuid())
  const recognition = useAnswerRecognition(recognitionId)
  const candidateChanged = useCallback((id: string, changed: boolean) => setCandidateDirty((old) => {
    const next = new Set(old); if (changed) next.add(id); else next.delete(id); return next
  }), [])
  const answerActions = useAnswerActions(problem.document_id)
  const actions = useWorkflowProblemActions(problem.id, problem.document_id)
  const client = useQueryClient()
  const dirty = draftDirty(draft)
  const allDirty = dirty || imagesDirty || answerFiles.length > 0 || candidateDirty.size > 0
  const view = draftProblem(draft)
  const canEdit = problem.capabilities?.can_edit === true && draft.base.capabilities?.can_edit === true
  const disabled = busy || !canEdit
  useEffect(() => {
    // Query notifications can briefly carry the pre-mutation projection. Never
    // rehydrate an older revision after accepting a successful save response.
    const dynamicChanged = problem.publication_status !== draft.base.publication_status ||
      JSON.stringify(problem.capabilities) !== JSON.stringify(draft.base.capabilities) ||
      JSON.stringify(problem.verification) !== JSON.stringify(draft.base.verification)
    if (!dirty && !busy && problem.revision >= draft.base.revision && (problem.revision > draft.base.revision || dynamicChanged)) setDraft(newDraft(problem))
  }, [problem, draft.base.revision, dirty, busy])
  useEffect(() => {
    if (verification && problem.verification?.id === verification.id) setVerification(problem.verification)
  }, [problem.verification, verification?.id])
  useEffect(() => {
    onDirtyChange(allDirty)
    return () => onDirtyChange(false)
  }, [allDirty, onDirtyChange])

  const recordFailure = (failure: unknown, prefix = '') => {
    const conflictError = failure instanceof ApiError && failure.status === 409
    setError(`${prefix}${failure instanceof Error ? failure.message : '操作失败'}${conflictError ? '；本地输入已保留。请读取最新版本并比较后再继续。' : ''}`)
    if (conflictError) setConflict(true)
  }
  const refresh = useCallback(() => {
    invalidateWorkflow(client, problem.document_id)
    void client.invalidateQueries({ queryKey: ['workflow-problem', problem.id] })
    onSaved?.()
  }, [client, problem.document_id, problem.id, onSaved])
  const save = async (confirmedPaths: string[] = []) => {
    setLockedConfirmation(null); setError(''); setMessage(''); setBusy(true)
    let current = draft
    let contentSaved = false
    try {
      const patch = contentPatch(current, current.base.revision, confirmedPaths)
      if (patch) {
        const saved = await actions.content.mutateAsync(patch)
        current = acceptSavedDraft(current, saved, 'content')
        setDraft(current); contentSaved = true
      }
      const analysis = analysisPatch(current, current.base.revision, confirmedPaths)
      if (analysis) {
        const saved = await actions.analysis.mutateAsync(analysis)
        current = acceptSavedDraft(current, saved, 'analysis')
        setDraft(current)
      }
      setMessage('草稿已保存；内容确认与发布仍需分别操作。')
      onSaved?.()
    } catch (failure) { recordFailure(failure, contentSaved ? '内容已保存，剩余解析尚未保存：' : '') }
    finally { setBusy(false) }
  }
  const requestSave = () => {
    const locked = draftLockedPaths(draft)
    if (locked.length) setLockedConfirmation(locked)
    else void save()
  }
  const lock = async (path: string, locked: boolean) => {
    if (allDirty || disabled) return
    setBusy(true); setError(''); setMessage('')
    try {
      const saved = await actions.locks.mutateAsync({ expected_revision: draft.base.revision, locks: { [path]: locked } })
      setDraft(newDraft(saved)); setMessage(locked ? '已显式 Lock；根模块保护对应全部小问。' : '已显式解除这个 Lock。其他锁保持不变。')
    } catch (failure) { recordFailure(failure) }
    finally { setBusy(false) }
  }
  const confirm = async () => {
    setBusy(true); setError(''); setMessage('')
    try {
      const saved = await actions.confirm.mutateAsync({ expected_revision: draft.base.revision })
      setDraft(newDraft(saved)); setMessage('当前内容已确认；没有生成或发布。')
    } catch (failure) { recordFailure(failure) }
    finally { setBusy(false) }
  }
  const generate = async (paths: string[], key: string) => {
    setError('')
    try {
      const result = await actions.generate.mutateAsync({ expected_revision: draft.base.revision, update_paths: paths, client_idempotency_key: key })
      setGeneration(result); setGenerationPaths(null)
    } catch (failure) { setError(failure instanceof Error ? failure.message : '生成请求未获确认，请读取最新状态；当前输入保持不变') }
  }
  const confirmImageLocks = () => {
    const paths = affectedLockedPaths(draft.base.field_meta, ['images'])
    if (paths.length && !window.confirm('题干配图已 Lock。确认人工修改，并保留这些 Lock？')) throw new Error('已取消；配图与 Lock 均未改变')
    return paths
  }
  const refreshAfterImage = async () => {
    try {
      const latest = await getWorkflowProblem(problem.id)
      setDraft((current) => draftDirty(current) ? rebaseDraft(current, latest) : newDraft(latest))
    }
    catch (failure) { setError(`配图操作已成功，但新版本读取失败：${failure instanceof Error ? failure.message : '请重新读取'}。不要重复上传。`) }
  }
  if (!canEdit && !allDirty) return <div className="wb-current"><div className="wb-lock-note">服务端返回只读能力；请从题库整卷退回后修改。</div><ProblemViewer problem={problem} /></div>
  return <section className="wb-current" aria-label="当前题编辑">
    <div className="wb-current-head"><h3>{problemTitle(view)}</h3><span className="wb-hint">稳定 ID：{problem.id} · v{draft.base.revision}</span></div>
    <div className="wb-action-row wb-sticky-actions">
      <Button variant="primary" size="sm" disabled={disabled || !dirty} onClick={requestSave}>{busy ? '保存中…' : '保存草稿'}</Button>
      <Button size="sm" disabled={disabled || allDirty || !problem.capabilities?.can_confirm_content || draft.base.content_confirmed} onClick={() => void confirm()}>确认本题内容</Button>
      <Button size="sm" disabled={disabled || allDirty || !problem.capabilities?.can_generate} onClick={() => { setError(''); setGenerationPaths([]) }}>AI 生成单题</Button>
      <Button size="sm" variant="ghost" disabled={imagesDirty} onClick={() => setPreview((value) => !value)} aria-pressed={preview} title={imagesDirty ? '请先上传或放弃待上传配图' : undefined}>{preview ? '返回编辑' : '题目预览'}</Button>
      {dirty && <Button size="sm" variant="ghost" disabled={busy} onClick={() => { if (window.confirm('放弃这道题未保存的内容与解析输入？')) { setDraft(newDraft(problem)); setError(''); setMessage('') } }}>放弃题目输入</Button>}
    </div>
    <div className="wb-hint">{allDirty ? '有未保存输入；离开会要求确认。生成与内容确认须先保存。' : draft.base.content_confirmed ? `内容已确认（v${draft.base.content_revision}）；保存答案不会自动发布。` : '内容待确认；保存草稿不等于确认内容。'}</div>
    {problem.revision !== draft.base.revision && dirty && <div className="wb-lock-note">服务端已更新至 v{problem.revision}，本地输入仍保留。<Button size="sm" onClick={() => setConflict(true)}>比较最新版本</Button></div>}
    {!canEdit && <div className="wb-lock-note">题目现在只读。未保存输入仍保留，可复制；禁止继续写入。</div>}
    {message && <div role="status" className="wb-success">{message}</div>}
    {error && <div role="alert" className="exam-error">{error} <Button size="sm" variant="ghost" onClick={() => setConflict(true)}>读取并比较</Button></div>}
    {generation && <GenerationStatus result={generation} onSettled={refresh} />}
    {verificationOperation && <GenerationStatus result={verificationOperation} onSettled={refresh} kind="verify" />}
    {preview ? <ProblemViewer problem={view} /> : <>
      <ContentEditor problem={view} disabled={disabled} lockDisabled={allDirty} onEdit={(path, value) => setDraft((current) => editDraft(current, path, value))} onLock={(path, locked) => void lock(path, locked)}
        onRemovePart={(id) => { if (window.confirm('从草稿移除此小问？请核对它的答案与 Lock；内容确认将失效。未保存前可以放弃此修改。')) setDraft((current) => removeDraftPart(current, id)) }} />
      <ImagesEditor problem={view} disabled={disabled || !problem.capabilities?.can_manage_images} unsavedFields={dirty} onDirtyChange={setImagesDirty} onLock={(path, locked) => void lock(path, locked)}
        onAdd={async (file, caption) => {
          const confirmed = confirmImageLocks(); setBusy(true); setError('')
          try {
            // Disable all canonical inputs before the asynchronous file read,
            // not only after it, so a late read cannot discard a new stem edit.
            const body = { image_data: await readImageData(file), caption: caption || null }
            await actions.addImage.mutateAsync({ body, expected_revision: draft.base.revision, confirmed_locked_paths: confirmed }); await refreshAfterImage()
          }
          catch (failure) { recordFailure(failure); throw failure }
          finally { setBusy(false) }
        }} onDelete={async (imageId) => {
          const confirmed = confirmImageLocks(); setBusy(true); setError('')
          try { await actions.deleteImage.mutateAsync({ imageId, expected_revision: draft.base.revision, confirmed_locked_paths: confirmed }); await refreshAfterImage() }
          catch (failure) { recordFailure(failure); throw failure }
          finally { setBusy(false) }
        }} />
      <AnalysisEditor problem={view} disabled={disabled} lockDisabled={allDirty} onEdit={(path, value) => setDraft((current) => editDraft(current, path, value))} onLock={(path, locked) => void lock(path, locked)}
        onGenerate={problem.capabilities?.can_generate ? (path) => { setError(''); setGenerationPaths([path]) } : undefined} />
      <VerificationPanel problem={draft.base} latest={verification} unsaved={allDirty} pending={busy || answerActions.verify.isPending || answerActions.skip.isPending} error={verificationError} unavailable={!answersEnabled}
        onVerify={(partId) => {
          if (!answersEnabled) return
          setVerificationError(''); void answerActions.verify.mutateAsync({ expected_revision: draft.base.revision, document_id: problem.document_id, problem_id: problem.id, part_id: partId }).then((result) => {
            setVerification(result)
            if (result.operation_id && result.job_id) setVerificationOperation({ operation_id: result.operation_id, job_id: result.job_id, operation: null, task: null })
          }).catch((failure) => setVerificationError(failure instanceof Error ? failure.message : '校验接口暂不可用；未改变答案'))
        }} onSkip={(partId) => {
          if (!answersEnabled) return
          setVerificationError(''); void answerActions.skip.mutateAsync({ expected_revision: draft.base.revision, document_id: problem.document_id, problem_id: problem.id, part_id: partId, reason: '老师明确选择跳过 AI 校验，发布前人工确认最终答案' }).then((result) => setVerification(result))
            .catch((failure) => setVerificationError(failure instanceof Error ? failure.message : '跳过记录保存失败；未改变答案或发布'))
        }} />
      {answersEnabled && <section className="wb-block" aria-label="图片答案识别">
        <h3>图片答案识别与候选确认</h3>
        <p className="wb-hint">原图独立保存，不清理手写、不自动覆盖答案。OCR 用量与可选 AI 校验分别记录，未知费用不是 0。</p>
        <input aria-label="选择答案原图" type="file" multiple accept="image/png,image/jpeg,image/webp" disabled={disabled || dirty || imagesDirty}
          onChange={(event) => { setAnswerFiles(Array.from(event.target.files ?? [])); ocrKey.current = uuid(); setAnswerError('') }} />
        {answerFiles.length > 0 && <span className="wb-hint">已选择 {answerFiles.length} 张答案原图</span>}
        <div className="wb-action-row">
          <Button size="sm" disabled={disabled || dirty || imagesDirty || !answerFiles.length || answerActions.recognize.isPending}
            onClick={() => {
              const form = new FormData()
              form.set('document_id', problem.document_id); form.set('problem_id', problem.id)
              form.set('expected_revision', String(draft.base.revision)); form.set('client_idempotency_key', ocrKey.current)
              answerFiles.forEach((file) => form.append('files', file))
              setAnswerError(''); setBusy(true)
              void answerActions.recognize.mutateAsync(form).then((receipt) => {
                setRecognitionId(receipt.id); setAnswerFiles([])
                if (receipt.operation_id && receipt.job_id) setRecognitionOperation({ operation_id: receipt.operation_id, job_id: receipt.job_id, operation: null, task: null })
              }).catch((failure) => setAnswerError(failure instanceof Error ? failure.message : '识别回执未获确认，请先查询任务，不要重复上传'))
                .finally(() => setBusy(false))
            }}>提交原图识别（不覆盖答案）</Button>
          {answerFiles.length > 0 && <Button size="sm" variant="ghost" disabled={busy} onClick={() => setAnswerFiles([])}>放弃待上传原图</Button>}
        </div>
        {recognitionOperation && <GenerationStatus result={recognitionOperation} kind="recognize" onSettled={refresh} />}
        {answerError && <div className="exam-error" role="alert">{answerError}</div>}
        {recognition.error && <div className="exam-error" role="alert">{recognition.error.message}</div>}
        {recognition.data && <AnswerCandidateEditor recognition={recognition.data} problem={draft.base} onDirtyChange={candidateChanged}
          onApply={async (decision) => {
            const candidate = recognition.data?.candidates?.find((item) => item.candidate_id === decision.binding.candidate_id)
            if (!candidate || decision.editedLatex !== (candidate.answer_latex || candidate.answer_text)) throw new Error('候选文本已修改；请复制到人工答案编辑，不能偷偷应用旧文本')
            setBusy(true)
            try {
              await answerActions.apply.mutateAsync({ recognitionId: recognition.data!.id,
                body: { items: [decision.binding], confirmed_locked_paths: decision.confirmedLockedPaths } })
              try {
                const latest = await getWorkflowProblem(problem.id)
                setDraft(newDraft(latest)); refresh()
              } catch (failure) {
                setAnswerError(`候选已应用，但新版本读取失败：${failure instanceof Error ? failure.message : '请重新读取'}；不要重复应用。`)
              }
            } finally { setBusy(false) }
          }} />}
      </section>}
    </>}
    {lockedConfirmation && <WorkbenchDialog title="确认人工修改锁定块" onClose={() => setLockedConfirmation(null)} footer={<>
      <Button variant="ghost" onClick={() => setLockedConfirmation(null)}>取消，保留输入</Button>
      <Button variant="primary" onClick={() => void save(lockedConfirmation)}>确认修改，保留 Lock</Button>
    </>}><p>以下块已被显式保护。此操作只确认人工修改，不解除任何 Lock：</p><ul>{lockedConfirmation.map((path) => <li key={path}>{fieldLabel(path)} <code>{path}</code></li>)}</ul></WorkbenchDialog>}
    {generationPaths && <GenerationDialog title="单题生成（保持原 Prompt）" problem={draft.base} initialPaths={generationPaths.length ? generationPaths : undefined} pending={actions.generate.isPending} error={error}
      allowed={!allDirty} onRefresh={async () => {
        try { const latest = await getWorkflowProblem(problem.id); setDraft((current) => draftDirty(current) ? current : newDraft(latest)) }
        catch (failure) { setError(failure instanceof Error ? failure.message : '读取最新状态失败') }
      }}
      onClose={() => setGenerationPaths(null)} onGenerate={(paths, key) => void generate(paths, key)} />}
    {conflict && <ConflictDialog draft={draft} onClose={() => setConflict(false)} onDiscard={(remote) => { setDraft(newDraft(remote)); setConflict(false); setError('') }}
      onRebase={(remote) => { setDraft(rebaseDraft(draft, remote)); setConflict(false); setError(''); setMessage('已明确保留本地修改；请核对后再次保存。Lock 确认会重新检查。') }} />}
  </section>
}
