import type { ReactNode } from 'react'
import { render } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { vi } from 'vitest'

const clients: QueryClient[] = []
export function renderPage(element: ReactNode, path: string, entry: string) {
  // jsdom AbortSignal and Node/undici Request come from different realms in
  // this existing test setup. Router requests stay local (no loaders/network).
  const NativeRequest = globalThis.Request
  vi.stubGlobal('Request', class extends NativeRequest {
    constructor(input: RequestInfo | URL, init: RequestInit = {}) {
      const { signal, ...options } = init
      super(input, options)
      if (signal) Object.defineProperty(this, 'signal', { value: signal })
    }
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  clients.push(client)
  const router = createMemoryRouter([
    { path, element },
    ...['/review', '/review/:documentId', '/library', '/jobs', '/my-problems'].filter((other) => other !== path).map((other) => ({ path: other, element: <div>destination:{other}</div> })),
  ], { initialEntries: [entry], future: { v7_relativeSplatPath: true } })
  return { ...render(<QueryClientProvider client={client}><RouterProvider router={router} future={{ v7_startTransition: true }} /></QueryClientProvider>), router, client }
}
export function clearPageClients() { clients.forEach((client) => client.clear()); clients.length = 0 }
export const jsonResponse = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
