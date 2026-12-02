import type { ReactNode } from 'react'
import { Navigate, Outlet } from 'react-router-dom'
import { useCurrentUser } from '../api/queries/auth'

type Role = 'admin' | 'user'

/** Navigation protection only; API endpoints must enforce the same permissions. */
export function RequireRole({
  roles,
  children,
}: {
  roles: readonly Role[]
  children?: ReactNode
}) {
  const user = useCurrentUser()
  if (user.isLoading) return <div role="status">正在确认访问权限…</div>
  if (user.isError || !user.data) return <Navigate to="/login" replace />
  if (!roles.includes(user.data.role)) return <Navigate to="/my-problems" replace />
  return children ?? <Outlet />
}

export function RoleHome() {
  const user = useCurrentUser()
  if (user.isLoading) return <div role="status">加载中…</div>
  if (user.isError || !user.data) return <Navigate to="/login" replace />
  return <Navigate to={user.data.role === 'admin' ? '/jobs' : '/my-problems'} replace />
}
