/**
 * 题干渲染器：支持混合 LaTeX 公式和 Markdown 表格
 */

import { Latex } from './Latex'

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

/** 题干渲染器：支持混合 LaTeX 公式和 Markdown 表格 */
export function StemRenderer({ content, className }: { content: string; className?: string }) {
  // 处理转义的换行符
  const processed = content.replace(/\\n/g, '\n')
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
  
  return <div className={className}>{result}</div>
}

export default StemRenderer
