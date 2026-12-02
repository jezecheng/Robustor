/**
 * 题干渲染器：支持混合 LaTeX 公式和 Markdown 表格，以及英语试卷
 * (letter) / title 结构的标题居中加粗。
 */

import { Latex } from './Latex'
import { parseStem, inferProblemType } from '../../constants/english'
import { splitStemBlocks } from './markdownTable'

/** 简单表格渲染 */
function SimpleTable({ rows, textMode }: { rows: string[][]; textMode?: 'latex' | 'plain' }) {
  return (
    <table style={{ borderCollapse: 'collapse', margin: '8px 0', fontSize: 13, width: '100%' }}>
      <thead><tr>{rows[0].map((cell, index) => <th key={index} scope="col" style={{ border: '1px solid var(--line)', padding: '6px 10px', background: 'var(--surface-2)' }}><Latex value={cell} mixed inline textMode={textMode} /></th>)}</tr></thead>
      <tbody>
        {rows.slice(1).map((row, i) => (
          <tr key={i}>
            {row.map((cell, j) => (
              <td
                key={j}
                style={{
                  border: '1px solid var(--line)',
                  padding: '6px 10px',
                  textAlign: 'center',
                }}
              >
                {cell ? <Latex value={cell === '…' || cell === '...' ? '…' : cell} mixed inline textMode={textMode} /> : null}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

type StemRendererProps = {
  /** 完整题干文本，可能包含 (letter) 和 title。 */
  content: string
  className?: string
  /** 试卷大题名（如 "Part 2 Grammar and Vocabulary / II. Cloze"），用于推断中文题型。 */
  section?: string
  /** 是否显示题目类型标签，默认 true。 */
  showType?: boolean
  /** 是否特殊渲染 title（居中加粗），默认 true。 */
  highlightTitle?: boolean
  /** 规范内容已提供 title/letter，不再从正文猜标题。 */
  parseHeader?: boolean
  textMode?: 'latex' | 'plain'
}

/** 题干渲染器：支持混合 LaTeX 公式和 Markdown 表格 */
export function StemRenderer({
  content,
  className,
  section,
  showType = true,
  highlightTitle = true,
  parseHeader = true,
  textMode = 'latex',
}: StemRendererProps) {
  // 题型推断
  const problemType = showType ? inferProblemType(section) : ''

  // 解析题干结构
  // The legacy header parser expands \\n tokens. If a real LaTeX command starts
  // with n, preserve the entire body instead of feeding it to that heuristic.
  const parsed = parseHeader && !/\\n[A-Za-z]/.test(content) ? parseStem(content) : { letter: '', title: '', body: content }
  const hasLetter = Boolean(parsed.letter)
  const hasTitle = Boolean(parsed.title)

  // 没有 title 时，把正文设为完整 content，保持原行为
  const bodyContent = hasLetter || hasTitle ? parsed.body : content

  // 处理转义的换行符
  // Only the literal legacy newline token, never \\nabla / \\newcommand.
  const processed = textMode === 'plain' ? bodyContent : bodyContent.replace(/\\n(?![A-Za-z])/g, '\n')
  const result = splitStemBlocks(processed).map((block, index) => block.type === 'table'
    ? <SimpleTable key={index} rows={block.rows} textMode={textMode} />
    : <span key={index}><Latex value={block.value} mixed textMode={textMode} /></span>)

  return (
    <div className={className}>
      {/* 中文题型标签 */}
      {problemType && (
        <div
          style={{
            display: 'inline-block',
            padding: '2px 10px',
            borderRadius: 999,
            background: 'var(--accent-soft)',
            color: 'var(--accent-ink)',
            fontSize: 11,
            fontWeight: 600,
            marginBottom: 8,
          }}
        >
          {problemType}
        </div>
      )}

      {/* 题组字母（如 II） */}
      {hasLetter && highlightTitle && (
        <div
          style={{
            fontSize: 14,
            fontWeight: 500,
            color: 'var(--ink-2)',
            marginBottom: hasTitle ? 4 : 10,
          }}
        >
          ({parsed.letter})
        </div>
      )}

      {/* 文章标题：居中加粗 */}
      {hasTitle && highlightTitle && (
        <div
          style={{
            textAlign: 'center',
            fontWeight: 700,
            fontSize: 15,
            margin: '6px 0 14px',
            letterSpacing: '0.01em',
          }}
        >
          <Latex value={parsed.title} mixed inline textMode={textMode} />
        </div>
      )}

      {/* 正文 */}
      {result}
    </div>
  )
}

export default StemRenderer
