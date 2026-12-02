import { act, cleanup, renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { clearCredentials, setCredentials } from './auth'
import { useIngest } from './ingest'

afterEach(() => { cleanup(); clearCredentials(); vi.unstubAllGlobals() })

it('keeps legacy ingest compatibility on the shared authenticated client, not a second unauthenticated fetch', async () => {
  setCredentials('FIXTURE_USER', 'FIXTURE_PASSWORD')
  const fetch = vi.fn(async (_path: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify({
    job_id: 'legacy-fixture-job', source_name: 'legacy-fixture.pdf', status: 'queued',
  }), { status: 200 }))
  vi.stubGlobal('fetch', fetch)
  const client = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  const hook = renderHook(useIngest, { wrapper })
  const file = new File(['%PDF-fixture'], 'legacy-fixture.pdf', { type: 'application/pdf' })
  await act(async () => { await hook.result.current.mutateAsync({ file, mode: 'full' }) })
  expect(fetch.mock.calls[0][0]).toBe('/api/exam/ingest')
  expect(new Headers(fetch.mock.calls[0][1]?.headers).get('Authorization')).toBe(`Basic ${btoa('FIXTURE_USER:FIXTURE_PASSWORD')}`)
  const body = fetch.mock.calls[0][1]?.body as FormData
  expect(body.get('file')).toBe(file); expect(body.get('mode')).toBe('full')
})
