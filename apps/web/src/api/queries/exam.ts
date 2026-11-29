import { useMutation, useQueryClient } from '@tanstack/react-query'
import { apiFetch } from '../client'

export type ExamImportResult = {
  document_id: string
  job_id: string
  paper_pages: number
  answer_pages: number
}

export type ExamImportInput = {
  paperFiles: File[]
  answerFiles: File[]
  subject: string
  skipSolutions: boolean
}

function importExam(input: ExamImportInput) {
  const form = new FormData()
  for (const file of input.paperFiles) form.append('paper_files', file)
  for (const file of input.answerFiles) form.append('answer_files', file)
  form.append('subject', input.subject)
  form.append('skip_solutions', String(input.skipSolutions))
  return apiFetch<ExamImportResult>('/exam/import', { method: 'POST', body: form })
}

export function useImportExam() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: importExam,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['documents'] })
    },
  })
}
