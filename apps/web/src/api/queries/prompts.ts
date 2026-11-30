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
  /** 所有学科共用的提示词（如科目识别） */
  global_scenarios: PromptScenario[]
  scenarios: PromptScenario[]
}

export function usePromptSubjects() {
  return useQuery({
    queryKey: ['prompt-subjects'],
    queryFn: () => authFetch<PromptSubject[]>('/api/prompts/subjects'),
    // 提示词由后端代码维护，打开页面时始终取最新版，避免改动后看到旧内容
    staleTime: 0,
    refetchOnMount: 'always',
  })
}

export function usePrompts(subject: string) {
  return useQuery({
    queryKey: ['prompts', subject],
    queryFn: () =>
      authFetch<PromptBundle>(`/api/prompts?subject=${encodeURIComponent(subject)}`),
    enabled: Boolean(subject),
    staleTime: 0,
    refetchOnMount: 'always',
  })
}
