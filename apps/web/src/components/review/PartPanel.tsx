import { useState } from 'react'
import type { ReactNode } from 'react'

/** Closed parts do not mount hundreds of editors; canonical edits live in the parent draft. */
export function PartPanel({ id, title, initialOpen = false, children }: {
  id: string; title: ReactNode; initialOpen?: boolean; children: () => ReactNode
}) {
  const [open, setOpen] = useState(initialOpen)
  return <details className="wb-part" open={open} data-part-id={id} onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>{title}</summary>
    {open && <div className="wb-editor-section">{children()}</div>}
  </details>
}
