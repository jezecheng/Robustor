import type { FieldMetadata } from './locks'
import { memo } from 'react'
import { lockCovers, lockedByPaths } from './locks'
import { formatDateTime, parseApiTime } from '../../utils/time'

const SOURCES: Record<string, string> = {
  ai: 'AI 生成', manual: '人工修改', ocr: '图片识别', extraction: '原卷提取',
  extract: '原卷提取', ingest: '原卷提取', legacy: '历史数据', unknown: '来源未知',
  legacy_manual: '历史人工修改', legacy_ai: '历史 AI',
}

export const FieldProvenance = memo(function FieldProvenance({ meta, path }: { meta?: FieldMetadata; path: string }) {
  const entries = Object.entries(meta ?? {})
    .filter(([key]) => lockCovers(key, path) || lockCovers(path, key))
    .map(([, entry]) => entry)
  const sources = [...new Set(entries.map((entry) => entry.source).filter((source) => source && source !== 'unknown'))]
  const source = sources.length > 1 ? `混合来源（${sources.map((item) => SOURCES[item] ?? item).join(' / ')}）` : SOURCES[sources[0] ?? 'unknown'] ?? sources[0]
  const version = Math.max(0, ...entries.map((entry) => entry.version ?? 0))
  const updated = [...entries].sort((a, b) => (parseApiTime(b.updated_at)?.getTime() ?? -Infinity) - (parseApiTime(a.updated_at)?.getTime() ?? -Infinity))[0]?.updated_at
  const locked = lockedByPaths(meta, path)
  return <span className="exam-provenance" title={updated ? `更新时间（GMT+8）：${formatDateTime(updated)}` : undefined}>
    {source}
    {version > 0 && ` · v${version}`}
    {locked.length > 0 && ' · 已 Lock'}
    {locked.length === 0 && entries.some((entry) => entry.locked) && ' · 部分字段 / 小问已 Lock'}
    {entries.some((entry) => entry.legacy_manual_protection) && ' · 历史人工保护'}
  </span>
})
