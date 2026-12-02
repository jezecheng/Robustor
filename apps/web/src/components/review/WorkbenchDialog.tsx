import { useEffect, useRef } from 'react'
import type { ReactNode } from 'react'
import { Button } from '../../ui/Button'

export function WorkbenchDialog({ title, onClose, children, footer, busy = false, wide = false }: {
  title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; busy?: boolean; wide?: boolean
}) {
  const ref = useRef<HTMLElement>(null)
  const close = useRef(onClose)
  close.current = onClose
  useEffect(() => {
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    ref.current?.focus()
    return () => { if (previous?.isConnected) previous.focus() }
  }, [])
  return <div className="wb-dialog-backdrop" onClick={() => !busy && close.current()} role="presentation">
    <section ref={ref} tabIndex={-1} className={`wb-dialog${wide ? ' wb-dialog-wide' : ''}`} role="dialog" aria-modal="true" aria-label={title}
      onClick={(event) => event.stopPropagation()} onKeyDown={(event) => {
        if (event.key === 'Escape' && !busy) { event.preventDefault(); close.current() }
        if (event.key === 'Tab') {
          const controls = Array.from(ref.current?.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href]') ?? [])
          const first = controls[0], last = controls[controls.length - 1]
          if (event.shiftKey && (document.activeElement === first || document.activeElement === ref.current)) { event.preventDefault(); (last ?? ref.current)?.focus() }
          else if (!event.shiftKey && (document.activeElement === last || document.activeElement === ref.current)) { event.preventDefault(); (first ?? ref.current)?.focus() }
        }
      }}>
      <header><h3>{title}</h3><Button size="sm" variant="ghost" onClick={onClose} disabled={busy} aria-label={`关闭${title}`}>关闭</Button></header>
      <div className="wb-dialog-body">{children}</div>
      {footer && <footer>{footer}</footer>}
    </section>
  </div>
}
