import '@testing-library/jest-dom/vitest'
import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ProtectedImage } from './ProtectedAsset'
import { createProtectedObjectUrl } from '../../api/client'

vi.mock('../../api/client', async () => ({ ...await vi.importActual<typeof import('../../api/client')>('../../api/client'), createProtectedObjectUrl: vi.fn() }))
afterEach(() => { cleanup(); vi.clearAllMocks() })

describe('protected image ownership', () => {
  it('fetches an authenticated object URL, never renders a naked protected asset URL, and revokes on change/unmount', async () => {
    const first = vi.fn(), second = vi.fn()
    vi.mocked(createProtectedObjectUrl).mockResolvedValueOnce({ url: 'blob:first', revoke: first }).mockResolvedValueOnce({ url: 'blob:second', revoke: second })
    const view = render(<ProtectedImage path="/assets/image-one/content" alt="题干附图" />)
    await waitFor(() => expect(screen.getByRole('img')).toHaveAttribute('src', 'blob:first'))
    expect(createProtectedObjectUrl).toHaveBeenCalledWith('/assets/image-one/content', expect.objectContaining({ signal: expect.any(AbortSignal) }))
    view.rerender(<ProtectedImage path="/media/legacy.png" alt="题干附图" />)
    await waitFor(() => expect(screen.getByRole('img')).toHaveAttribute('src', 'blob:second'))
    expect(first).toHaveBeenCalledTimes(1)
    view.unmount()
    expect(second).toHaveBeenCalledTimes(1)
  })
  it('revokes a late response that arrives after the component unmounts', async () => {
    let resolve!: (value: Awaited<ReturnType<typeof createProtectedObjectUrl>>) => void
    vi.mocked(createProtectedObjectUrl).mockImplementationOnce(() => new Promise((done) => { resolve = done }))
    const revoke = vi.fn()
    const view = render(<ProtectedImage path="/assets/late/content" alt="迟到图片" />)
    view.unmount()
    await act(async () => { resolve({ url: 'blob:late', revoke }) })
    expect(revoke).toHaveBeenCalledTimes(1)
  })
})
