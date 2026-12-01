import { useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { Icon } from './Icon'
import { Button } from './Button'
import type { ApiError } from '../api/client'
import type { icons } from 'lucide-react'
import { useCurrentUser, useLogout } from '../api/queries/auth'
import { useIngestJobs } from '../api/queries/ingest'

type IconName = keyof typeof icons

interface NavItem {
  to: string
  label: string
  icon: IconName
  badge?: number  // 红色角标数字（可选）
}

interface NavGroup {
  label: string
  items: NavItem[]
}

// 管理员菜单
const ADMIN_NAV_GROUPS: NavGroup[] = [
  {
    label: '上传',
    items: [
      { to: '/upload', label: '上传资料', icon: 'Upload' },
      { to: '/review', label: '校对台', icon: 'ClipboardCheck' },
      { to: '/jobs', label: '任务队列', icon: 'ListTodo' },
    ],
  },
  {
    label: '管理',
    items: [
      { to: '/library', label: '题库', icon: 'Library' },
      { to: '/knowledge', label: '知识图谱', icon: 'GitBranch' },
    ],
  },
  {
    label: '系统',
    items: [
      { to: '/users', label: '用户管理', icon: 'Users' },
      { to: '/prompts', label: '提示词', icon: 'FileText' },
      { to: '/ai-usage', label: 'AI 用量', icon: 'Cpu' },
      { to: '/settings', label: '设置', icon: 'Settings' },
    ],
  },
]

// 普通用户菜单
const USER_NAV_GROUPS: NavGroup[] = [
  {
    label: '错题',
    items: [
      { to: '/my-problems', label: '我的错题', icon: 'BookX' },
      { to: '/pick-problems', label: '从题库选题', icon: 'Library' },
    ],
  },
  {
    label: '分析',
    items: [
      { to: '/analysis', label: '薄弱点', icon: 'ChartBar' },
    ],
  },
  {
    label: '导出',
    items: [
      { to: '/export', label: 'Anki 卡片', icon: 'Download' },
    ],
  },
]

export default function Layout() {
  const [toast, setToast] = useState<string>('')
  const location = useLocation()
  const navigate = useNavigate()
  const currentUser = useCurrentUser()
  const logout = useLogout()

  const isAdmin = currentUser.data?.role === 'admin'

  // 待校对数量（用于侧边栏红色角标）
  const ingestJobs = useIngestJobs(50)
  const pendingReviewCount =
    ingestJobs.data?.filter((j) => j.status === 'review').length ?? 0

  // 把待校对数量注入到 nav item 的 badge 里（仅 admin 可见）
  const navGroups = isAdmin
    ? ADMIN_NAV_GROUPS.map((g) =>
        g.label === '上传'
          ? {
              ...g,
              items: g.items.map((it) =>
                it.to === '/review' ? { ...it, badge: pendingReviewCount } : it,
              ),
            }
          : g,
      )
    : USER_NAV_GROUPS

  useEffect(() => {
    const onError = (event: Event) => {
      const detail = (event as CustomEvent<ApiError>).detail
      setToast(detail?.message || '请求失败')
    }
    window.addEventListener('api-error', onError)
    return () => window.removeEventListener('api-error', onError)
  }, [])

  useEffect(() => {
    if (!toast) return
    const timer = window.setTimeout(() => setToast(''), 3600)
    return () => window.clearTimeout(timer)
  }, [toast])

  useEffect(() => {
    document.title = 'Robustor · 错题本'
  }, [location.pathname])

  // 未登录时跳转到登录页
  useEffect(() => {
    if (currentUser.isError || (currentUser.isFetched && !currentUser.data)) {
      navigate('/login')
    }
  }, [currentUser.isError, currentUser.isFetched, currentUser.data, navigate])

  if (currentUser.isLoading) {
    return (
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100vh' }}>
        加载中...
      </div>
    )
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-brand">
          <span className="topbar-mark">R</span>
          Robustor
          <span className="topbar-sub">{isAdmin ? '管理后台' : '错题本'}</span>
        </div>
        <div className="topbar-right" style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
          <span style={{ fontSize: 13 }}>
            {currentUser.data?.display_name}
            {isAdmin && <span style={{ color: 'var(--accent)', marginLeft: 4 }}>(管理员)</span>}
          </span>
          <Button size="sm" variant="ghost" onClick={() => logout.mutate()}>
            退出
          </Button>
        </div>
      </header>

      <nav className="sidebar">
        {navGroups.map((group) => (
          <div key={group.label} className="nav-group">
            <div className="sidebar-group">{group.label}</div>
            {group.items.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                className={({ isActive }) => `nav-item${isActive ? ' active' : ''}`}
              >
                <Icon name={item.icon} size={18} />
                <span>{item.label}</span>
                {item.badge !== undefined && item.badge > 0 && (
                  <span className="nav-badge">{item.badge}</span>
                )}
              </NavLink>
            ))}
          </div>
        ))}
      </nav>

      <main className="content">
        <Outlet />
      </main>

      {toast && <div className="toast">{toast}</div>}
    </div>
  )
}
