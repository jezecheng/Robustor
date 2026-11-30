/**
 * 登录页面
 */

import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Button } from '../ui/Button'
import { useLogin } from '../api/queries/auth'

export default function Login() {
  const navigate = useNavigate()
  const login = useLogin()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    
    if (!username || !password) {
      setError('请输入用户名和密码')
      return
    }

    login.mutate(
      { username, password },
      {
        onSuccess: (user) => {
          // 根据角色跳转到不同页面
          if (user.role === 'admin') {
            navigate('/upload')
          } else {
            navigate('/my-problems')
          }
        },
        onError: (err) => {
          setError(err.message || '登录失败')
        },
      }
    )
  }

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: 'var(--surface-1)',
      }}
    >
      <div
        style={{
          width: 360,
          padding: 'var(--space-5)',
          background: 'var(--surface-2)',
          borderRadius: 'var(--radius-lg)',
          boxShadow: '0 4px 24px rgba(0,0,0,0.1)',
        }}
      >
        <div style={{ textAlign: 'center', marginBottom: 'var(--space-4)' }}>
          <div style={{ fontSize: 32, fontWeight: 700, marginBottom: 'var(--space-2)' }}>
            <span style={{ color: 'var(--accent)' }}>R</span>obustor
          </div>
          <div className="muted">智能错题本系统</div>
        </div>

        <form onSubmit={handleSubmit}>
          <div className="stack" style={{ gap: 'var(--space-3)' }}>
            <div>
              <label
                htmlFor="username"
                style={{ display: 'block', fontSize: 13, marginBottom: 4, color: 'var(--fg-2)' }}
              >
                用户名
              </label>
              <input
                id="username"
                type="text"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="请输入用户名"
                autoComplete="username"
                style={{
                  width: '100%',
                  padding: '10px 12px',
                  border: '1px solid var(--line)',
                  borderRadius: 'var(--radius-sm)',
                  fontSize: 14,
                  background: 'var(--surface-1)',
                }}
              />
            </div>

            <div>
              <label
                htmlFor="password"
                style={{ display: 'block', fontSize: 13, marginBottom: 4, color: 'var(--fg-2)' }}
              >
                密码
              </label>
              <input
                id="password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="请输入密码"
                autoComplete="current-password"
                style={{
                  width: '100%',
                  padding: '10px 12px',
                  border: '1px solid var(--line)',
                  borderRadius: 'var(--radius-sm)',
                  fontSize: 14,
                  background: 'var(--surface-1)',
                }}
              />
            </div>

            {error && (
              <div
                style={{
                  padding: 'var(--space-2)',
                  background: 'var(--red-soft)',
                  color: 'var(--red)',
                  borderRadius: 'var(--radius-sm)',
                  fontSize: 13,
                }}
              >
                {error}
              </div>
            )}

            <Button
              type="submit"
              variant="primary"
              disabled={login.isPending}
              style={{ width: '100%', marginTop: 'var(--space-2)' }}
            >
              {login.isPending ? '登录中...' : '登录'}
            </Button>
          </div>
        </form>

        <div
          style={{
            marginTop: 'var(--space-4)',
            paddingTop: 'var(--space-3)',
            borderTop: '1px solid var(--line)',
            textAlign: 'center',
            fontSize: 12,
            color: 'var(--fg-3)',
          }}
        >
          管理员默认账户：admin / admin123
        </div>
      </div>
    </div>
  )
}
