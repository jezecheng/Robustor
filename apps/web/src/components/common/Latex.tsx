import { useMemo } from 'react'
import katex from 'katex'
import 'katex/dist/katex.min.css'

export type LatexProps = {
  value: string
  block?: boolean
  className?: string
  /** 整段题干：中文与 $...$、\(...\) 混排。去掉数学定界符后整体交给 KaTeX，换行转 \\ 。 */
  mixed?: boolean
}

/** 题干混排预处理：保留 LaTeX 命令，去掉行内/行间数学定界符，换行换成 KaTeX 换行。 */
export function normalizeMixedLatex(source: string): string {
  return source
    .replace(/\$\$/g, '')
    .replace(/\$/g, '')
    .replace(/\\\[/g, '')
    .replace(/\\\]/g, '')
    .replace(/\\\(/g, '')
    .replace(/\\\)/g, '')
    .replace(/\r/g, '')
    .replace(/\n/g, '\\\\ ')
}

/** 全站唯一 KaTeX 渲染入口。throwOnError=false，失败降级为原文，绝不白屏。 */
export function Latex({ value, block = false, className = '', mixed = false }: LatexProps) {
  const html = useMemo(() => {
    const raw = (value ?? '').trim()
    if (!raw) return ''
    const source = mixed ? normalizeMixedLatex(raw) : raw
    try {
      return katex.renderToString(source, {
        throwOnError: false,
        displayMode: block,
        output: 'html',
        strict: false,
      })
    } catch {
      return ''
    }
  }, [value, block, mixed])

  if (!html) {
    return value ? <code className="latex-raw">{value}</code> : <span className="muted">—</span>
  }
  return (
    <span
      className={['latex', block ? 'latex-block' : '', className].filter(Boolean).join(' ')}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  )
}

export default Latex
