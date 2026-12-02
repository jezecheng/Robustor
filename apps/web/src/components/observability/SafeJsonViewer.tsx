import { useMemo, useState } from 'react'
import { observationJson } from './redaction'
import './observability.css'

export function SafeJsonViewer({ value, title }: { value: unknown; title?: string }) {
  const content = useMemo(() => observationJson(value), [value])
  return <pre className="obs-json" aria-label={title}>{content}</pre>
}

/** Search/copy only the sanitized view, never the original API payload. */
export function DebugSnapshotViewer({ value }: { value: unknown }) {
  const content = useMemo(() => observationJson(value), [value])
  const [search, setSearch] = useState('')
  const [copyState, setCopyState] = useState('')
  const lines = content.split('\n')
  const needle = search.trim().toLocaleLowerCase()
  const matches = needle ? lines.flatMap((line, index) => line.toLocaleLowerCase().includes(needle) ? [index] : []) : []
  const context = new Set(matches.flatMap((index) => [index - 1, index, index + 1]))
  const shown = needle ? lines.filter((_, index) => context.has(index)).join('\n') : content

  async function copy() {
    try {
      await navigator.clipboard.writeText(content)
      setCopyState('已复制脱敏快照')
    } catch {
      setCopyState('复制失败，可在下方手动选择文本')
    }
  }

  return <section className="card">
    <header className="card-head obs-wrap">
      <div className="grow"><h2 className="card-title">调试快照</h2><p className="card-sub">仅展示脱敏内容；图片编码、密钥和物理路径不在此展开。</p></div>
      <label className="obs-search">搜索快照<input className="input" type="search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="输入关键词" /></label>
      <button className="btn btn-secondary btn-sm" type="button" onClick={() => void copy()}>复制脱敏快照</button>
    </header>
    <div className="card-body">
      {copyState && <p className="obs-note" role="status">{copyState}</p>}
      {needle && <p className="obs-note" role="status">匹配 {matches.length} 行，显示相邻上下文；复制仍包含完整脱敏快照。</p>}
      <pre className="obs-json obs-debug-json" aria-label="脱敏调试内容">{shown || '没有匹配的内容'}</pre>
    </div>
  </section>
}
