/**
 * 认证 API
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { encodeBasicCredentials } from '../basicAuth'

const API_BASE = import.meta.env.VITE_API_BASE || ''

// 存储认证信息
let authCredentials: { username: string; password: string } | null = null

export function setCredentials(username: string, password: string) {
  authCredentials = { username, password }
  localStorage.setItem('auth', JSON.stringify({ username, password }))
}

export function clearCredentials() {
  authCredentials = null
  localStorage.removeItem('auth')
}

export function getCredentials(): { username: string; password: string } | null {
  if (authCredentials) return authCredentials
  const stored = localStorage.getItem('auth')
  if (stored) {
    try {
      authCredentials = JSON.parse(stored)
      return authCredentials
    } catch {
      return null
    }
  }
  return null
}

function getAuthHeader(): string | null {
  const creds = getCredentials()
  if (!creds) return null
  return encodeBasicCredentials(creds.username, creds.password)
}

export async function authFetch<T>(path: string, options: RequestInit = {}): Promise<T> {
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
    if (response.status === 401) {
      clearCredentials()
      window.location.href = '/login'
      throw new Error('未登录或登录已过期')
    }
    const data = await response.json().catch(() => ({}))
    throw new Error(data.detail || `HTTP ${response.status}`)
  }

  return response.json()
}

// ========== Types ==========

export interface LoginResponse {
  id: string
  username: string
  display_name: string
  role: 'admin' | 'user'
}

export interface UserOut {
  id: string
  username: string
  display_name: string
  role: 'admin' | 'user'
  is_active: boolean
  created_at: string
}

// ========== Hooks ==========

export function useLogin() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (params: { username: string; password: string }) => {
      setCredentials(params.username, params.password)
      try {
        const result = await authFetch<LoginResponse>('/api/auth/me')
        return result
      } catch (e) {
        clearCredentials()
        throw e
      }
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['auth-me'] })
    },
  })
}

export function useLogout() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => {
      clearCredentials()
    },
    onSuccess: () => {
      queryClient.clear()
      window.location.href = '/login'
    },
  })
}

export function useCurrentUser() {
  return useQuery({
    queryKey: ['auth-me'],
    queryFn: () => {
      if (!getCredentials()) return null
      return authFetch<LoginResponse>('/api/auth/me')
    },
    retry: false,
    staleTime: 5 * 60 * 1000, // 5 分钟
  })
}

export function useUsers() {
  return useQuery({
    queryKey: ['users'],
    queryFn: () => authFetch<UserOut[]>('/api/auth/users'),
  })
}

export function useCreateUser() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (params: { username: string; password: string; display_name?: string; role?: string }) =>
      authFetch<UserOut>('/api/auth/users', {
        method: 'POST',
        body: JSON.stringify(params),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['users'] })
    },
  })
}

export function useUpdateUser() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (params: { userId: string; display_name?: string; is_active?: boolean }) =>
      authFetch<UserOut>(`/api/auth/users/${params.userId}`, {
        method: 'PATCH',
        body: JSON.stringify({
          display_name: params.display_name,
          is_active: params.is_active,
        }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['users'] })
    },
  })
}

export function useResetPassword() {
  return useMutation({
    mutationFn: (params: { userId: string; newPassword: string }) =>
      authFetch<{ success: boolean; message: string }>(`/api/auth/users/${params.userId}/reset-password`, {
        method: 'POST',
        body: JSON.stringify({ new_password: params.newPassword }),
      }),
  })
}

export function useDeleteUser() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (userId: string) =>
      authFetch<{ success: boolean; message: string }>(`/api/auth/users/${userId}`, {
        method: 'DELETE',
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['users'] })
    },
  })
}
