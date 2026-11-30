import { useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { Icon } from './Icon'
import type { ApiError } from '../api/client'
import type { icons } from 'lucide-react'

type IconName = keyof typeof icons

interface NavItem {
  to: string
  label: string
  icon: IconName
}

interface NavGroup {
  label: string
  items: NavItem[]
}

const NAV_GROUPS: NavGroup[] = [
  {
    label: '上传',
    items: [
      { to: '/upload', label: '上传资料', icon: 'Upload' },
      { to: '/jobs', label: '任务队列', icon: 'ListTodo' },
    ],
  },
  {
    label: '整理',
    items: [
      { to: '/library', label: '题库', icon: 'Library' },
      { to: '/problems', label: '错题本', icon: 'BookX' },
    ],
  },
  {
    label: '分析',
    items: [
      { to: '/knowledge', label: '知识图谱', icon: 'GitBranch' },
      { to: '/analysis', label: '薄弱点', icon: 'ChartBar' },
    ],
  },
  {
    label: '导出',
    items: [
      { to: '/export', label: 'Anki 卡片', icon: 'Download' },
    ],
  },
  {
    label: '系统',
    items: [
      { to: '/ai-usage', label: 'AI 用量', icon: 'Cpu' },
      { to: '/settings', label: '设置', icon: 'Settings' },
    ],
  },
]

export default function Layout() {
  const [toast, setToast] = useState<string>('')
  const location = useLocation()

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
    document.title = 'Robustor · 错题本 Prototype'
  }, [location.pathname])

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-brand">
          <span className="topbar-mark">R</span>
          Robustor
          <span className="topbar-sub">错题本 prototype</span>
        </div>
        <div className="topbar-right">
          <span className="muted mono">mock pipeline</span>
        </div>
      </header>

      <nav className="sidebar">
        {NAV_GROUPS.map((group) => (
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
