import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiFetch, postJSON } from '../client'
import type { components } from '../types'
import { invalidateWorkflow, requireRevision } from './workflow'
import type { RevisionPatch, SparsePatch } from './workflow'

export type RecognitionOut = components['schemas']['RecognitionOut']
export type RecognitionCandidateOut = components['schemas']['RecognitionCandidateOut']
export type RecognitionApplyItemIn = components['schemas']['RecognitionApplyItemIn']
export type RecognitionApplyIn = Omit<SparsePatch<components['schemas']['RecognitionApplyIn']>, 'items'> & {
  items: (Pick<RecognitionApplyItemIn, 'candidate_id' | 'problem_id' | 'expected_revision'> & Partial<Pick<RecognitionApplyItemIn, 'part_id'>>)[]
}
export type VerificationOut = components['schemas']['VerificationOut']
export type VerifyAnswerIn = RevisionPatch<components['schemas']['VerifyIn']>
export type SkipVerificationIn = RevisionPatch<components['schemas']['VerificationSkipIn']>

const quiet = { notifyOnError: false }
const idPath = (id: string) => encodeURIComponent(id)

/** M0 has no recognize multipart input DTO yet. Keep FormData explicit; B1 owns its field contract. */
export function recognizeAnswers(form: FormData) {
  const revision = Number(form.get('expected_revision'))
  requireRevision(revision)
  return apiFetch<RecognitionOut>('/answers/recognize', { method: 'POST', body: form, ...quiet })
}

export function getAnswerRecognition(id: string, signal?: AbortSignal) {
  return apiFetch<RecognitionOut>(`/answers/recognitions/${idPath(id)}`, { signal, ...quiet })
}

/** Do not add edited LaTeX to the strict DTO until the shared contract includes it. */
export function applyAnswerRecognition(id: string, body: RecognitionApplyIn) {
  if (!body.items.length) throw new Error('请先确认至少一个候选绑定')
  body.items.forEach((item) => requireRevision(item.expected_revision))
  return postJSON<RecognitionOut>(`/answers/recognitions/${idPath(id)}/apply`, body, quiet).then((receipt) => {
    if (receipt.id !== id) throw new Error('候选应用回执身份不一致，请查询原记录，不要重复应用')
    return receipt
  })
}

export function verifyAnswer(body: VerifyAnswerIn) {
  requireRevision(body.expected_revision)
  return postJSON<VerificationOut>('/answers/verify', body, quiet)
}

export function skipAnswerVerification(body: SkipVerificationIn) {
  requireRevision(body.expected_revision)
  return postJSON<VerificationOut>('/answers/verification/skip', body, quiet)
}

export function useAnswerRecognition(id: string | undefined) {
  return useQuery({
    queryKey: ['answer-recognition', id],
    queryFn: ({ signal }) => getAnswerRecognition(id as string, signal),
    enabled: Boolean(id), retry: false,
    refetchInterval: (query) => {
      if (query.state.error) return false
      const status = query.state.data?.status
      return !status || ['queued', 'running', 'cancel_requested'].includes(status) ? 2500 : false
    },
    refetchIntervalInBackground: false,
  })
}

export function useAnswerActions(documentId: string) {
  const client = useQueryClient()
  const changed = () => invalidateWorkflow(client, documentId)
  const recognize = useMutation({ mutationFn: recognizeAnswers, onSuccess: changed })
  const apply = useMutation({ mutationFn: ({ recognitionId, body }: { recognitionId: string; body: RecognitionApplyIn }) => applyAnswerRecognition(recognitionId, body), onSuccess: (receipt, input) => {
    client.setQueryData(['answer-recognition', input.recognitionId], receipt)
    changed(); void client.invalidateQueries({ queryKey: ['answer-recognition', input.recognitionId] })
  } })
  const verify = useMutation({ mutationFn: verifyAnswer, onSuccess: changed })
  const skip = useMutation({ mutationFn: skipAnswerVerification, onSuccess: changed })
  return { recognize, apply, verify, skip }
}
