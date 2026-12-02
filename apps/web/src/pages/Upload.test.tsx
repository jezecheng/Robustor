import '@testing-library/jest-dom/vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import Upload from './Upload'
import { OPEN_UPLOAD_EVENT } from '../components/upload/uploadQueue'

afterEach(cleanup)

function Destination() {
  const location = useLocation()
  return <output>{location.pathname}{location.search}</output>
}

function renderLegacy(url: string) {
  return render(<MemoryRouter initialEntries={[url]}><Routes>
    <Route path="/upload" element={<Upload />} />
    <Route path="*" element={<Destination />} />
  </Routes></MemoryRouter>)
}

describe('/upload is navigation compatibility only', () => {
  it('opens the global dialog and navigates to the task center without another uploader/workbench', async () => {
    const opened = vi.fn()
    window.addEventListener(OPEN_UPLOAD_EVENT, opened)
    try {
      renderLegacy('/upload')
      await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('/jobs'))
      expect(opened).toHaveBeenCalledTimes(1)
      expect(screen.queryByRole('button', { name: '开始提取' })).not.toBeInTheDocument()
    } finally { window.removeEventListener(OPEN_UPLOAD_EVENT, opened) }
  })

  it.each(['ingest', 'selective'])('redirects old ?%s job references to task detail, never back to upload validation', async (parameter) => {
    renderLegacy(`/upload?${parameter}=legacy-job`)
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('/jobs?task=legacy-job'))
  })

  it('redirects an explicit stable document reference directly to review', async () => {
    renderLegacy('/upload?document_id=stable-document')
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('/review/stable-document'))
  })
})
