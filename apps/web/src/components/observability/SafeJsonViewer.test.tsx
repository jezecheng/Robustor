import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DebugSnapshotViewer } from './SafeJsonViewer'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
describe('read-only debug snapshot tools', () => {
  it('searches sanitized data and copies the full sanitized snapshot', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { clipboard: { writeText }, userAgent: 'fixture' })
    render(<DebugSnapshotViewer value={{ request_id: 'request-1', request: { prompt: '正常题干', api_key: 'sk-fixture-secret-123', image_url: `data:image/png;base64,${'A'.repeat(200)}` }, response: { answer: '答案 42' }, debug_path: '/Users/teacher/debug' }} />)
    expect(screen.getByLabelText('脱敏调试内容')).not.toHaveTextContent('sk-fixture-secret-123')
    expect(screen.getByLabelText('脱敏调试内容')).not.toHaveTextContent('/Users/teacher')
    fireEvent.change(screen.getByLabelText('搜索快照'), { target: { value: '答案' } })
    expect(screen.getByLabelText('脱敏调试内容')).toHaveTextContent('答案 42')
    fireEvent.click(screen.getByRole('button', { name: '复制脱敏快照' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1))
    const copied = writeText.mock.calls[0][0]
    expect(copied).toContain('正常题干')
    expect(copied).toContain('答案 42')
    expect(copied).not.toContain('sk-fixture-secret-123')
    expect(copied).not.toContain('data:image')
  })
})
