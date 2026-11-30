/**
 * 用户管理页面（管理员）
 */

import { useState } from 'react'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { Sheet } from '../ui/Sheet'
import {
  useUsers,
  useCreateUser,
  useUpdateUser,
  useResetPassword,
  useDeleteUser,
  type UserOut,
} from '../api/queries/auth'

function formatTime(isoString: string) {
  return new Date(isoString).toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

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
          setError(err.message)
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
          setError(err.message)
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
          <h1 className="page-title">👥 用户管理</h1>
          <p className="page-desc">管理系统用户，创建新用户或重置密码</p>
        </div>
        <Button variant="primary" onClick={() => setShowCreateDialog(true)}>
          + 创建用户
        </Button>
      </div>

      <Card>
        <table style={{ width: '100%', borderCollapse: 'collapse' }}>
          <thead>
            <tr style={{ borderBottom: '1px solid var(--line)' }}>
              <th style={{ textAlign: 'left', padding: 'var(--space-2)', fontSize: 13, color: 'var(--fg-2)' }}>
                用户名
              </th>
              <th style={{ textAlign: 'left', padding: 'var(--space-2)', fontSize: 13, color: 'var(--fg-2)' }}>
                显示名
              </th>
              <th style={{ textAlign: 'left', padding: 'var(--space-2)', fontSize: 13, color: 'var(--fg-2)' }}>
                角色
              </th>
              <th style={{ textAlign: 'left', padding: 'var(--space-2)', fontSize: 13, color: 'var(--fg-2)' }}>
                状态
              </th>
              <th style={{ textAlign: 'left', padding: 'var(--space-2)', fontSize: 13, color: 'var(--fg-2)' }}>
                创建时间
              </th>
              <th style={{ textAlign: 'right', padding: 'var(--space-2)', fontSize: 13, color: 'var(--fg-2)' }}>
                操作
              </th>
            </tr>
          </thead>
          <tbody>
            {users.data?.map((user) => (
              <tr key={user.id} style={{ borderBottom: '1px solid var(--line)' }}>
                <td style={{ padding: 'var(--space-2)', fontSize: 14 }}>
                  <code>{user.username}</code>
                </td>
                <td style={{ padding: 'var(--space-2)', fontSize: 14 }}>{user.display_name}</td>
                <td style={{ padding: 'var(--space-2)', fontSize: 14 }}>
                  <span
                    style={{
                      padding: '2px 8px',
                      borderRadius: 'var(--radius-sm)',
                      fontSize: 12,
                      background: user.role === 'admin' ? 'var(--accent-soft)' : 'var(--surface-3)',
                      color: user.role === 'admin' ? 'var(--accent)' : 'var(--fg-2)',
                    }}
                  >
                    {user.role === 'admin' ? '管理员' : '普通用户'}
                  </span>
                </td>
                <td style={{ padding: 'var(--space-2)', fontSize: 14 }}>
                  <span style={{ color: user.is_active ? 'var(--green)' : 'var(--red)' }}>
                    {user.is_active ? '正常' : '已禁用'}
                  </span>
                </td>
                <td style={{ padding: 'var(--space-2)', fontSize: 13, color: 'var(--fg-3)' }}>
                  {formatTime(user.created_at)}
                </td>
                <td style={{ padding: 'var(--space-2)', textAlign: 'right' }}>
                  <div style={{ display: 'flex', gap: 'var(--space-1)', justifyContent: 'flex-end' }}>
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
                    <Button size="sm" variant="ghost" onClick={() => handleToggleActive(user)}>
                      {user.is_active ? '禁用' : '启用'}
                    </Button>
                    {user.role !== 'admin' && (
                      <Button size="sm" variant="ghost" onClick={() => handleDelete(user)}>
                        删除
                      </Button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>

        {users.isLoading && (
          <div style={{ padding: 'var(--space-4)', textAlign: 'center', color: 'var(--fg-3)' }}>
            加载中...
          </div>
        )}

        {users.data?.length === 0 && (
          <div style={{ padding: 'var(--space-4)', textAlign: 'center', color: 'var(--fg-3)' }}>
            暂无用户
          </div>
        )}
      </Card>

      {/* 创建用户弹窗 */}
      <Sheet open={showCreateDialog} onClose={() => setShowCreateDialog(false)} title="创建用户">
        <div className="stack" style={{ gap: 'var(--space-3)' }}>
          <div>
            <label style={{ display: 'block', fontSize: 13, marginBottom: 4 }}>用户名 *</label>
            <input
              type="text"
              value={newUser.username}
              onChange={(e) => setNewUser({ ...newUser, username: e.target.value })}
              placeholder="登录用户名"
              style={{
                width: '100%',
                padding: '8px 12px',
                border: '1px solid var(--line)',
                borderRadius: 'var(--radius-sm)',
              }}
            />
          </div>
          <div>
            <label style={{ display: 'block', fontSize: 13, marginBottom: 4 }}>密码 *</label>
            <input
              type="password"
              value={newUser.password}
              onChange={(e) => setNewUser({ ...newUser, password: e.target.value })}
              placeholder="至少 6 位"
              style={{
                width: '100%',
                padding: '8px 12px',
                border: '1px solid var(--line)',
                borderRadius: 'var(--radius-sm)',
              }}
            />
          </div>
          <div>
            <label style={{ display: 'block', fontSize: 13, marginBottom: 4 }}>显示名</label>
            <input
              type="text"
              value={newUser.display_name}
              onChange={(e) => setNewUser({ ...newUser, display_name: e.target.value })}
              placeholder="可选，默认使用用户名"
              style={{
                width: '100%',
                padding: '8px 12px',
                border: '1px solid var(--line)',
                borderRadius: 'var(--radius-sm)',
              }}
            />
          </div>
          <div>
            <label style={{ display: 'block', fontSize: 13, marginBottom: 4 }}>角色</label>
            <select
              value={newUser.role}
              onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}
              style={{
                width: '100%',
                padding: '8px 12px',
                border: '1px solid var(--line)',
                borderRadius: 'var(--radius-sm)',
              }}
            >
              <option value="user">普通用户</option>
              <option value="admin">管理员</option>
            </select>
          </div>

          {error && (
            <div style={{ color: 'var(--red)', fontSize: 13 }}>{error}</div>
          )}

          <div style={{ display: 'flex', gap: 'var(--space-2)', justifyContent: 'flex-end' }}>
            <Button variant="ghost" onClick={() => setShowCreateDialog(false)}>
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
        onClose={() => setShowResetDialog(null)}
        title={`重置密码 - ${showResetDialog?.username}`}
      >
        <div className="stack" style={{ gap: 'var(--space-3)' }}>
          <div>
            <label style={{ display: 'block', fontSize: 13, marginBottom: 4 }}>新密码</label>
            <input
              type="password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              placeholder="至少 6 位"
              style={{
                width: '100%',
                padding: '8px 12px',
                border: '1px solid var(--line)',
                borderRadius: 'var(--radius-sm)',
              }}
            />
          </div>

          {error && (
            <div style={{ color: 'var(--red)', fontSize: 13 }}>{error}</div>
          )}

          <div style={{ display: 'flex', gap: 'var(--space-2)', justifyContent: 'flex-end' }}>
            <Button variant="ghost" onClick={() => setShowResetDialog(null)}>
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
