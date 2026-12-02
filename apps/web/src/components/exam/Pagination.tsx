import { Button } from '../../ui/Button'

export function Pagination({ page, size, total, onPage, disabled, label = '列表' }: {
  page: number; size: number; total: number; onPage: (page: number) => void; disabled?: boolean; label?: string
}) {
  const pages = Math.max(1, Math.ceil(total / size))
  return <nav className="wb-pagination" aria-label={`${label}分页`}>
    <span className="muted">共 {total} 项 · 第 {page} / {pages} 页</span>
    <Button type="button" size="sm" variant="ghost" disabled={disabled || page <= 1} onClick={() => onPage(page - 1)} aria-label={`${label}上一页`}>上一页</Button>
    <Button type="button" size="sm" variant="ghost" disabled={disabled || page >= pages} onClick={() => onPage(page + 1)} aria-label={`${label}下一页`}>下一页</Button>
  </nav>
}
