/**
 * 用户错题本 API
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getCredentials } from './auth'

const API_BASE = import.meta.env.VITE_API_BASE || ''

function getAuthHeader(): string | null {
  const creds = getCredentials()
  if (!creds) return null
  return 'Basic ' + btoa(`${creds.username}:${creds.password}`)
}

async function authFetch<T>(path: string, options: RequestInit = {}): Promise<T> {
  const authHeader = getAuthHeader()
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string>),
  }
  if (authHeader) {
    headers['Authorization'] = authHeader
  }

  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  })

  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    throw new Error(data.detail || `HTTP ${response.status}`)
  }

  return response.json()
}

// ========== Types ==========

export interface UserWrongProblem {
  id: string
  problem_id: string
  note: string
  review_count: number
  last_review_at: string | null
  created_at: string
  // 关联的题目信息
  problem: {
    id: string
    stem_text: string
    stem_latex: string
    subject: string
    document_name: string
    analysis_status: string
  }
}

// ========== Hooks ==========

/** 获取用户的错题列表 */
export function useMyWrongProblems() {
  return useQuery({
    queryKey: ['my-wrong-problems'],
    queryFn: () => authFetch<UserWrongProblem[]>('/api/user/wrong-problems'),
  })
}

/** 添加错题到我的错题本 */
export function useAddWrongProblem() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (params: { problemId: string; note?: string }) =>
      authFetch<UserWrongProblem>('/api/user/wrong-problems', {
        method: 'POST',
        body: JSON.stringify({
          problem_id: params.problemId,
          note: params.note || '',
        }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['my-wrong-problems'] })
    },
  })
}

/** 更新错题笔记 */
export function useUpdateWrongProblem() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (params: { id: string; note?: string }) =>
      authFetch<UserWrongProblem>(`/api/user/wrong-problems/${params.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ note: params.note }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['my-wrong-problems'] })
    },
  })
}

/** 记录复习 */
export function useReviewWrongProblem() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      authFetch<UserWrongProblem>(`/api/user/wrong-problems/${id}/review`, {
        method: 'POST',
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['my-wrong-problems'] })
    },
  })
}

/** 从错题本移除 */
export function useRemoveWrongProblem() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      authFetch<{ success: boolean }>(`/api/user/wrong-problems/${id}`, {
        method: 'DELETE',
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['my-wrong-problems'] })
    },
  })
}
