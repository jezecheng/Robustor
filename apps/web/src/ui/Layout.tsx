import { useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { Icon } from './Icon'
import { Button } from './Button'
import type { ApiError } from '../api/client'
import type { icons } from 'lucide-react'
import { useCurrentUser, useLogout } from '../api/queries/auth'
import { UploadDialogHost, openUploadDialog } from '../components/upload'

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

// 老师首版复用 admin；学生侧菜单权限保持独立，路由守卫由 Integrator 接线。
const ADMIN_NAV_GROUPS: NavGroup[] = [
  {
    label: '老师工作台',
    items: [
      { to: '/jobs', label: '任务中心', icon: 'ListTodo' },
      { to: '/review', label: '校验台', icon: 'ClipboardCheck' },
      { to: '/library', label: '已发布题库', icon: 'Library' },
      { to: '/ai-usage', label: 'AI 用量', icon: 'Cpu' },
    ],
  },
  {
    label: '管理',
    items: [
      { to: '/knowledge', label: '知识图谱', icon: 'GitBranch' },
      { to: '/users', label: '用户管理', icon: 'Users' },
    ],
  },
  {
    label: '系统',
    items: [
      { to: '/prompts', label: '提示词', icon: 'FileText' },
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

  // 不用最近 N 个 Job 推断草稿总数，也不让学生轮询老师任务接口。
  // 后续如需 badge，应由分页 workflow API 的真实 total 提供。
  const navGroups = isAdmin ? ADMIN_NAV_GROUPS : USER_NAV_GROUPS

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
    const item = navGroups.flatMap((group) => group.items).find((entry) =>
      location.pathname === entry.to || location.pathname.startsWith(`${entry.to}/`),
    )
    document.title = `${item?.label || (isAdmin ? '老师工作台' : '错题本')} · Robustor`
  }, [location.pathname, isAdmin, navGroups])

  // 未登录时跳转到登录页
  useEffect(() => {
    if (currentUser.isError || (currentUser.isFetched && !currentUser.data)) {
      navigate('/login')
    }
  }, [currentUser.isError, currentUser.isFetched, currentUser.data, navigate])

  if (currentUser.isLoading || !currentUser.data) {
    return (
      <div className="loading-screen" role="status">
        正在读取登录信息…
      </div>
    )
  }

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">跳到主要内容</a>
      <header className="topbar">
        <div className="topbar-brand">
          <span className="topbar-mark">R</span>
          Robustor
          <span className="topbar-sub">{isAdmin ? '老师工作台' : '错题本'}</span>
        </div>
        <div className="topbar-right">
          <span className="topbar-timezone">GMT+8</span>
          {isAdmin && (
            <Button
              size="sm"
              variant="primary"
              onClick={() => openUploadDialog()}
            >
              <Icon name="Upload" size={16} />
              上传试卷
            </Button>
          )}
          <span className="topbar-user">
            {currentUser.data?.display_name}
            {isAdmin && <span className="status status-info">老师</span>}
          </span>
          <Button size="sm" variant="ghost" onClick={() => logout.mutate()} disabled={logout.isPending}>
            退出
          </Button>
        </div>
      </header>

      <nav className="sidebar" aria-label={isAdmin ? '老师导航' : '学生导航'}>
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

      <main className="content" id="main-content" tabIndex={-1}>
        <Outlet />
      </main>

      {isAdmin && <UploadDialogHost />}
      {toast && <div className="toast" role="status" aria-live="polite">{toast}</div>}
    </div>
  )
}
