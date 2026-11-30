/**
 * 提示词（只读）API
 */

import { useQuery } from '@tanstack/react-query'
import { authFetch } from './auth'

export interface PromptSubject {
  subject: string
  label: string
  scenario_count: number
}

export interface PromptScenario {
  key: string
  name: string
  scene: string
  system: string
  user: string
  variables: string[]
}

export interface PromptBundle {
  subject: string
  label: string
  version: string
  scenarios: PromptScenario[]
}

export function usePromptSubjects() {
  return useQuery({
    queryKey: ['prompt-subjects'],
    queryFn: () => authFetch<PromptSubject[]>('/api/prompts/subjects'),
    staleTime: 5 * 60 * 1000,
  })
}

export function usePrompts(subject: string) {
  return useQuery({
    queryKey: ['prompts', subject],
    queryFn: () =>
      authFetch<PromptBundle>(`/api/prompts?subject=${encodeURIComponent(subject)}`),
    enabled: Boolean(subject),
    staleTime: 5 * 60 * 1000,
  })
}
