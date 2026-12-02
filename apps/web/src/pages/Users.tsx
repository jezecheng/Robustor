/**
 * 用户管理页面（管理员）
 */

import { useState } from 'react'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { Sheet } from '../ui/Sheet'
import { redactSensitiveText } from '../api/client'
import { formatDateTime } from '../utils/time'
import {
  useUsers,
  useCreateUser,
  useUpdateUser,
  useResetPassword,
  useDeleteUser,
  type UserOut,
} from '../api/queries/auth'

export default function Users() {
  const users = useUsers()
  const createUser = useCreateUser()
  const updateUser = useUpdateUser()
  const resetPassword = useResetPassword()
  const deleteUser = useDeleteUser()

  const [showCreateDialog, setShowCreateDialog] = useState(false)
  const [showResetDialog, setShowResetDialog] = useState<UserOut | null>(null)
  const [newUser, setNewUser] = useState({ username: '', password: '', display_name: '', role: 'user' })
  const [newPassword, setNewPassword] = useState('')
  const [error, setError] = useState('')

  const closeCreateDialog = () => {
    setShowCreateDialog(false)
    setNewUser((previous) => ({ ...previous, password: '' }))
    setError('')
  }

  const closeResetDialog = () => {
    setShowResetDialog(null)
    setNewPassword('')
    setError('')
  }

  const handleCreate = () => {
    if (!newUser.username || !newUser.password) {
      setError('用户名和密码不能为空')
      return
    }
    if (newUser.password.length < 6) {
      setError('密码长度至少 6 位')
      return
    }

    createUser.mutate(
      {
        username: newUser.username,
        password: newUser.password,
        display_name: newUser.display_name || newUser.username,
        role: newUser.role,
      },
      {
        onSuccess: () => {
          setShowCreateDialog(false)
          setNewUser({ username: '', password: '', display_name: '', role: 'user' })
          setError('')
        },
        onError: (err) => {
          setError(redactSensitiveText(err.message))
        },
      }
    )
  }

  const handleResetPassword = () => {
    if (!showResetDialog) return
    if (newPassword.length < 6) {
      setError('密码长度至少 6 位')
      return
    }

    resetPassword.mutate(
      { userId: showResetDialog.id, newPassword },
      {
        onSuccess: () => {
          setShowResetDialog(null)
          setNewPassword('')
          setError('')
        },
        onError: (err) => {
          setError(redactSensitiveText(err.message))
        },
      }
    )
  }

  const handleToggleActive = (user: UserOut) => {
    updateUser.mutate({ userId: user.id, is_active: !user.is_active })
  }

  const handleDelete = (user: UserOut) => {
    if (!confirm(`确定要删除用户 ${user.username} 吗？`)) return
    deleteUser.mutate(user.id)
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1 className="page-title">用户管理</h1>
          <p className="page-desc">管理系统用户，创建新用户或重置密码</p>
        </div>
        <div className="page-actions">
          <Button variant="primary" onClick={() => { setError(''); setShowCreateDialog(true) }}>
            + 创建用户
          </Button>
        </div>
      </div>

      <Card title="用户列表" subtitle={users.data ? `共 ${users.data.length} 位用户` : undefined}>
        <div className="table-scroll" role="region" aria-label="用户列表" tabIndex={0}>
          <table className="data-table">
            <caption className="sr-only">系统用户；创建时间为 GMT+8</caption>
            <thead>
              <tr>
                <th scope="col">用户名</th>
                <th scope="col">显示名</th>
                <th scope="col">角色</th>
                <th scope="col">状态</th>
                <th scope="col">创建时间（GMT+8）</th>
                <th scope="col" className="cell-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              {users.data?.map((user) => (
                <tr key={user.id}>
                  <td><code>{user.username}</code></td>
                  <td>{user.display_name}</td>
                  <td>
                    <span className={`status ${user.role === 'admin' ? 'status-info' : 'status-neutral'}`}>
                      {user.role === 'admin' ? '管理员 / 老师' : '普通用户'}
                    </span>
                  </td>
                  <td>
                    <span className={`status ${user.is_active ? 'status-success' : 'status-danger'}`}>
                      {user.is_active ? '正常' : '已禁用'}
                    </span>
                  </td>
                  <td className="cell-time">{formatDateTime(user.created_at)}</td>
                  <td className="cell-actions">
                    <div className="row row-end gap-1">
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => {
                          setShowResetDialog(user)
                          setNewPassword('')
                          setError('')
                        }}
                      >
                        重置密码
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => handleToggleActive(user)} disabled={updateUser.isPending}>
                        {user.is_active ? '禁用' : '启用'}
                      </Button>
                      {user.role !== 'admin' && (
                        <Button size="sm" variant="danger" onClick={() => handleDelete(user)} disabled={deleteUser.isPending}>
                          删除
                        </Button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {users.isLoading && <div className="loading-state" role="status">加载中…</div>}
        {users.isError && (
          <div className="alert alert-error" role="alert">
            {redactSensitiveText(users.error.message)}
            <Button size="sm" variant="ghost" onClick={() => void users.refetch()}>重试</Button>
          </div>
        )}
        {users.data?.length === 0 && <div className="loading-state">暂无用户</div>}
      </Card>

      {(updateUser.error || deleteUser.error) && (
        <div className="alert alert-error" role="alert">
          {redactSensitiveText((updateUser.error || deleteUser.error)!.message)}
        </div>
      )}

      {/* 创建用户弹窗 */}
      <Sheet open={showCreateDialog} onClose={closeCreateDialog} title="创建用户">
        <div className="stack">
          <div className="field">
            <label className="field-label" htmlFor="create-username">用户名 *</label>
            <input
              id="create-username"
              className="input"
              type="text"
              autoComplete="off"
              value={newUser.username}
              onChange={(e) => setNewUser({ ...newUser, username: e.target.value })}
              placeholder="登录用户名"
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="create-password">密码 *</label>
            <input
              id="create-password"
              className="input"
              type="password"
              autoComplete="new-password"
              value={newUser.password}
              onChange={(e) => setNewUser({ ...newUser, password: e.target.value })}
              placeholder="至少 6 位"
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="create-display-name">显示名</label>
            <input
              id="create-display-name"
              className="input"
              type="text"
              value={newUser.display_name}
              onChange={(e) => setNewUser({ ...newUser, display_name: e.target.value })}
              placeholder="可选，默认使用用户名"
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="create-role">角色</label>
            <select
              id="create-role"
              className="input"
              value={newUser.role}
              onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}
            >
              <option value="user">普通用户</option>
              <option value="admin">管理员 / 老师</option>
            </select>
          </div>

          {error && (
            <div className="alert alert-error" role="alert">{error}</div>
          )}

          <div className="row row-end gap-2">
            <Button variant="ghost" onClick={closeCreateDialog}>
              取消
            </Button>
            <Button variant="primary" onClick={handleCreate} disabled={createUser.isPending}>
              {createUser.isPending ? '创建中...' : '创建'}
            </Button>
          </div>
        </div>
      </Sheet>

      {/* 重置密码弹窗 */}
      <Sheet
        open={!!showResetDialog}
        onClose={closeResetDialog}
        title={`重置密码 - ${showResetDialog?.username}`}
      >
        <div className="stack">
          <div className="field">
            <label className="field-label" htmlFor="reset-password">新密码</label>
            <input
              id="reset-password"
              className="input"
              type="password"
              autoComplete="new-password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              placeholder="至少 6 位"
            />
          </div>

          {error && (
            <div className="alert alert-error" role="alert">{error}</div>
          )}

          <div className="row row-end gap-2">
            <Button variant="ghost" onClick={closeResetDialog}>
              取消
            </Button>
            <Button variant="primary" onClick={handleResetPassword} disabled={resetPassword.isPending}>
              {resetPassword.isPending ? '重置中...' : '确认重置'}
            </Button>
          </div>
        </div>
      </Sheet>
    </div>
  )
}
