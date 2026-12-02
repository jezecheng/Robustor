import { useMemo } from 'react'
import type { ReactNode } from 'react'
import katex from 'katex'
import 'katex/dist/katex.min.css'

export type LatexProps = {
  value: string
  block?: boolean
  className?: string
  /** 整段题干：中文与 $...$、\(...\)、$$...$$、\[...\] 混排。文字按普通文本渲染，公式交给 KaTeX。 */
  mixed?: boolean
  /** 混排模式下作为行内片段（可跟在标签后面），默认独占一行靠左。 */
  inline?: boolean
  /** 规范英语题干的 plain 模式不把空号/下划线/单位误判成公式。 */
  textMode?: 'latex' | 'plain'
}

type Segment = { kind: 'text' | 'inline' | 'block'; value: string }

const MIXED_PATTERN = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\$([^$\n]+?)\$|\\\(([\s\S]+?)\\\)/g

/** 中文、全角标点：含这些字符的片段不可能是纯公式（避免把填空横线等误判成 LaTeX）。 */
const CJK_RE = /[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]/

/** 希腊字母 Unicode 范围（大写 Α–Ω + 小写 α–ω，排除 CJK 兼容区）。 */
const GREEK_RE = /[\u0391-\u03c9]/

/** 数学运算符 / 关系符：中文乘除号、居中圆点、不等式、无穷。 */
const MATH_PUNCT_RE = /[×÷·≤≥≠∞±√∠⊥∥△∑∫π°]/

/** 纯物理/数学片段：数字、字母、指数/下标、希腊字母、数学符号、反斜杠命令。 */
const RUN_IS_MATH_RE = /(\\[a-zA-Z]+)|\^|_|[a-zA-Z]\s*\/\s*[a-zA-Z]|(\d+\.?\d*\s*[a-zA-ZΩΩμ]+)|×|÷|·|≤|≥|≠|∞|±|√|∠|⊥|∥|△|∑|∫|π|°/

/** 无数学定界符的旧数据：不含中文且含 LaTeX 语法，才整体按公式渲染。 */
function looksLikeLatex(source: string): boolean {
  return !CJK_RE.test(source) && /\\[a-zA-Z]+|\^|_/.test(source)
}

/**
 * 文字片段里可能夹着没写 $ 的公式（如 `15(\sqrt{5}-1)\text{cm}`、`7.2×10^3 J`、`R = ρ·S`）。
 * 按中文/全角标点切段，非中文片段若含 LaTeX 命令 / 希腊字母 / 数学符号 / 科学计数法，就按公式渲染。
 */
function splitTextRuns(source: string): { value: string; math: boolean }[] {
  const parts = source.split(/([\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]+)/)
  const runs: { value: string; math: boolean }[] = []
  for (const part of parts) {
    if (!part) continue
    if (CJK_RE.test(part)) {
      runs.push({ value: part, math: false })
    } else {
      // 反斜杠命令 / 希腊字母 / 数学符号 / 科学计数法 / 指数下标 → 交给 KaTeX
      const math =
        /\\[a-zA-Z]+/.test(part) ||
        GREEK_RE.test(part) ||
        MATH_PUNCT_RE.test(part) ||
        /\^|_/.test(part) ||
        /\d+\.?\d*\s*[a-zA-Z]+/.test(part) // 数字 + 字母单位（如 10 kg, 3 m/s）
      runs.push({ value: part, math })
    }
  }
  return runs
}

/** 按数学定界符把混排文本切成 文字 / 行内公式 / 行间公式。 */
export function splitMixedLatex(source: string): Segment[] {
  const segments: Segment[] = []
  let lastIndex = 0
  let match: RegExpExecArray | null
  MIXED_PATTERN.lastIndex = 0
  while ((match = MIXED_PATTERN.exec(source)) !== null) {
    if (match.index > lastIndex) {
      segments.push({ kind: 'text', value: source.slice(lastIndex, match.index) })
    }
    if (match[1] !== undefined || match[2] !== undefined) {
      segments.push({ kind: 'block', value: match[1] ?? match[2] ?? '' })
    } else {
      segments.push({ kind: 'inline', value: match[3] ?? match[4] ?? '' })
    }
    lastIndex = MIXED_PATTERN.lastIndex
  }
  if (lastIndex < source.length) {
    segments.push({ kind: 'text', value: source.slice(lastIndex) })
  }
  return segments
}

/** 单个公式渲染；失败返回 null，空公式返回空串。 */
function renderMath(tex: string, displayMode: boolean): string | null {
  const trimmed = tex.trim()
  if (!trimmed) return ''
  try {
    const opts = {
      throwOnError: false,
      displayMode,
      output: 'html',
      strict: false,
      // 解析失败时用当前文字颜色显示原文，避免刺眼的红色错误块
      errorColor: 'currentColor',
      // 让 KaTeX 直接识别 Unicode 希腊字母（ρ σ α β 等），不必写 \rho 命令
      unicodeTex: true,
    } as katex.KatexOptions
    return katex.renderToString(trimmed, opts)
  } catch {
    return null
  }
}

/** 文字片段：内部再识别未加 $ 的公式并嵌入 KaTeX。 */
function TextRun({ value }: { value: string }) {
  return (
    <>
      {splitTextRuns(value).map((run, index) => {
        if (!run.math) {
          const lines = run.value.split('\n')
          return (
            <span key={index}>
              {lines.map((line, lineIndex) => (
                <span key={lineIndex}>
                  {lineIndex > 0 && <br />}
                  {line}
                </span>
              ))}
            </span>
          )
        }
        const html = renderMath(run.value, false)
        if (!html) return <span key={index}>{run.value}</span>
        return (
          <span
            key={index}
            className="latex-mixed-inline"
            dangerouslySetInnerHTML={{ __html: html }}
          />
        )
      })}
    </>
  )
}

/** 全站唯一 KaTeX 渲染入口。throwOnError=false，失败降级为原文，绝不白屏。 */
export function Latex({ value, block = false, className = '', mixed = false, inline = false, textMode = 'latex' }: LatexProps) {
  const content = useMemo<ReactNode>(() => {
    const raw = (value ?? '').trim()
    if (!raw) return null

    if (textMode === 'plain') {
      return <span className={className} style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{value}</span>
    }

    const mixedClass = ['latex-mixed', inline ? 'latex-mixed-inline-mode' : '', className]
      .filter(Boolean)
      .join(' ')

    if (!mixed) {
      const html = renderMath(raw, block)
      if (!html) return <code className="latex-raw">{value}</code>
      return (
        <span
          className={['latex', block ? 'latex-block' : '', className].filter(Boolean).join(' ')}
          dangerouslySetInnerHTML={{ __html: html }}
        />
      )
    }

    const hasDelimiter = /\$|\\\(|\\\[/.test(raw)
    if (!hasDelimiter) {
      if (looksLikeLatex(raw)) {
        const html = renderMath(raw, block)
        if (html) {
          return (
            <span
              className={['latex', 'latex-block', className].filter(Boolean).join(' ')}
              dangerouslySetInnerHTML={{ __html: html }}
            />
          )
        }
      }
      return (
        <span className={mixedClass}>
          <TextRun value={raw} />
        </span>
      )
    }

    return (
      <span className={['latex', mixedClass].filter(Boolean).join(' ')}>
        {splitMixedLatex(raw).map((segment, index) => {
          if (segment.kind === 'text') {
            return <TextRun key={index} value={segment.value} />
          }
          const html = renderMath(segment.value, segment.kind === 'block')
          if (html === null) {
            return (
              <code key={index} className="latex-raw">
                {segment.value}
              </code>
            )
          }
          if (!html) return null
          return (
            <span
              key={index}
              className={segment.kind === 'block' ? 'latex-mixed-block' : 'latex-mixed-inline'}
              dangerouslySetInnerHTML={{ __html: html }}
            />
          )
        })}
      </span>
    )
  }, [value, block, mixed, inline, className, textMode])

  if (content === null) {
    return value ? <code className="latex-raw">{value}</code> : <span className="muted">—</span>
  }
  return <>{content}</>
}

export default Latex
