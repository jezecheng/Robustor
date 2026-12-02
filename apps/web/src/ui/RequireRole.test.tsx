import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useCurrentUser } from '../api/queries/auth'
import { RequireRole, RoleHome } from './RequireRole'

vi.mock('../api/queries/auth', () => ({ useCurrentUser: vi.fn() }))

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

function mockUser(role: 'admin' | 'user' | null, loading = false) {
  vi.mocked(useCurrentUser).mockReturnValue({
    data: role ? { id: 'test', username: 'test', display_name: 'Test', role } : null,
    isLoading: loading,
    isError: false,
  } as ReturnType<typeof useCurrentUser>)
}

function openPage(home = false) {
  render(
    <MemoryRouter initialEntries={[home ? '/' : '/jobs']}>
      <Routes>
        <Route path="/" element={<RoleHome />} />
        <Route element={<RequireRole roles={['admin']} />}>
          <Route path="/jobs" element={<div>老师任务中心</div>} />
        </Route>
        <Route path="/my-problems" element={<div>学生错题本</div>} />
        <Route path="/login" element={<div>请登录</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('teacher route permissions', () => {
  it('allows teachers to enter the task center', () => {
    mockUser('admin')
    openPage()
    expect(screen.getByText('老师任务中心')).toBeTruthy()
  })

  it('redirects students even when they enter an admin URL directly', () => {
    mockUser('user')
    openPage()
    expect(screen.getByText('学生错题本')).toBeTruthy()
  })

  it('redirects unauthenticated visitors to login', () => {
    mockUser(null)
    openPage()
    expect(screen.getByText('请登录')).toBeTruthy()
  })

  it('does not render protected content while authentication is loading', () => {
    mockUser(null, true)
    openPage()
    expect(screen.getByRole('status')).toBeTruthy()
    expect(screen.queryByText('老师任务中心')).toBeNull()
  })

  it('uses the task center as the teacher landing page', () => {
    mockUser('admin')
    openPage(true)
    expect(screen.getByText('老师任务中心')).toBeTruthy()
  })

  it('uses the student workspace as the student landing page', () => {
    mockUser('user')
    openPage(true)
    expect(screen.getByText('学生错题本')).toBeTruthy()
  })
})
