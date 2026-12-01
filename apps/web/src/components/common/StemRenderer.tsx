/**
 * 题干渲染器：支持混合 LaTeX 公式和 Markdown 表格，以及英语试卷
 * (letter) / title 结构的标题居中加粗。
 */

import { Latex } from './Latex'
import { parseStem, inferProblemType } from '../../constants/english'

/** Markdown 表格分隔行检测 */
function isDividerRow(cells: string[]): boolean {
  return cells.length > 0 && cells.every(cell => /^:?-{2,}:?$/.test(cell))
}

/** 简单表格渲染 */
function SimpleTable({ content }: { content: string }) {
  const rows = content.trim().split('\n').filter(line => line.includes('|'))
  if (rows.length === 0) return <Latex value={content} mixed />

  const parseRow = (row: string) => {
    let line = row.trim()
    if (line.startsWith('|')) line = line.slice(1)
    if (line.endsWith('|')) line = line.slice(0, -1)
    return line.split('|').map(cell => cell.trim())
  }

  const data = rows.map(parseRow).filter(cells => !isDividerRow(cells))

  return (
    <table style={{ borderCollapse: 'collapse', margin: '8px 0', fontSize: 13, width: '100%' }}>
      <tbody>
        {data.map((row, i) => (
          <tr key={i} style={{ background: i === 0 ? 'var(--surface-2)' : undefined }}>
            {row.map((cell, j) => (
              <td
                key={j}
                style={{
                  border: '1px solid var(--line)',
                  padding: '6px 10px',
                  textAlign: 'center',
                  fontWeight: i === 0 ? 500 : 400,
                }}
              >
                {cell ? <Latex value={cell === '…' || cell === '...' ? '…' : cell} mixed inline /> : null}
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
}

/** 题干渲染器：支持混合 LaTeX 公式和 Markdown 表格 */
export function StemRenderer({
  content,
  className,
  section,
  showType = true,
  highlightTitle = true,
}: StemRendererProps) {
  // 题型推断
  const problemType = showType ? inferProblemType(section) : ''

  // 解析题干结构
  const parsed = parseStem(content)
  const hasLetter = Boolean(parsed.letter)
  const hasTitle = Boolean(parsed.title)

  // 没有 title 时，把正文设为完整 content，保持原行为
  const bodyContent = hasLetter || hasTitle ? parsed.body : content

  // 处理转义的换行符
  const processed = bodyContent.replace(/\\n/g, '\n')
  const lines = processed.split('\n')
  const result: JSX.Element[] = []
  let currentNonTable: string[] = []
  let currentTable: string[] = []
  
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]
    const hasMultiplePipes = (line.match(/\|/g) || []).length >= 2
    
    if (hasMultiplePipes) {
      if (currentNonTable.length > 0) {
        result.push(<span key={`text-${i}`}><Latex value={currentNonTable.join('\n')} mixed /></span>)
        currentNonTable = []
      }
      currentTable.push(line)
    } else {
      if (currentTable.length > 0) {
        result.push(<SimpleTable key={`table-${i}`} content={currentTable.join('\n')} />)
        currentTable = []
      }
      currentNonTable.push(line)
    }
  }
  
  // 处理剩余内容
  if (currentNonTable.length > 0) {
    result.push(<span key="text-end"><Latex value={currentNonTable.join('\n')} mixed /></span>)
  }
  if (currentTable.length > 0) {
    result.push(<SimpleTable key="table-end" content={currentTable.join('\n')} />)
  }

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
          <Latex value={parsed.title} mixed inline />
        </div>
      )}

      {/* 正文 */}
      {result}
    </div>
  )
}

export default StemRenderer
