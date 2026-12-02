/** Rendering-only Markdown recognition. A pipe inside math is never a column. */
type ScanState = { math: string | null; code: number | null }
export type StemBlock = { type: 'text'; value: string } | { type: 'table'; rows: string[][] }

function escaped(source: string, index: number): boolean {
  let count = 0
  for (let position = index - 1; position >= 0 && source[position] === '\\'; position--) count++
  return count % 2 === 1
}

function scanRow(source: string, initial: ScanState = { math: null, code: null }) {
  const state = { ...initial }
  const cells: string[] = []
  let start = 0
  for (let index = 0; index < source.length; index++) {
    if (escaped(source, index)) continue
    if (source[index] === '`' && !state.math) {
      let length = 1
      while (source[index + length] === '`') length++
      if (state.code === length) state.code = null
      else if (state.code === null) state.code = length
      index += length - 1
      continue
    }
    if (state.code !== null) continue
    if (state.math) {
      if (source.startsWith(state.math, index)) { index += state.math.length - 1; state.math = null }
      continue
    }
    if (source.startsWith('$$', index)) { state.math = '$$'; index++; continue }
    if (source[index] === '$') { state.math = '$'; continue }
    if (source.startsWith('\\(', index)) { state.math = '\\)'; index++; continue }
    if (source.startsWith('\\[', index)) { state.math = '\\]'; index++; continue }
    if (source[index] === '|') { cells.push(source.slice(start, index).trim()); start = index + 1 }
  }
  if (!cells.length) return { cells: null, state }
  cells.push(source.slice(start).trim())
  if (cells[0] === '' && source.trimStart().startsWith('|')) cells.shift()
  if (cells[cells.length - 1] === '' && source.trimEnd().endsWith('|')) cells.pop()
  return { cells: cells.length >= 2 ? cells : null, state }
}

export function markdownTableCells(source: string): string[] | null {
  return scanRow(source).cells
}

function isDivider(cells: string[] | null): cells is string[] {
  return Boolean(cells && cells.length >= 2 && cells.every((cell) => /^:?-{3,}:?$/.test(cell)))
}

export function splitStemBlocks(source: string): StemBlock[] {
  const lines = source.split('\n')
  const blocks: StemBlock[] = []
  let text: string[] = []
  let state: ScanState = { math: null, code: null }
  let fencedCode: string | null = null
  const flush = () => { if (text.length) { blocks.push({ type: 'text', value: text.join('\n') }); text = [] } }
  for (let index = 0; index < lines.length; index++) {
    const fence = lines[index].trimStart().match(/^(`{3,}|~{3,})/)
    if (fence && !state.math) {
      if (!fencedCode) fencedCode = fence[1]
      else if (fence[1][0] === fencedCode[0] && fence[1].length >= fencedCode.length) fencedCode = null
      text.push(lines[index])
      continue
    }
    if (fencedCode) { text.push(lines[index]); continue }
    const header = scanRow(lines[index], state)
    const divider = index + 1 < lines.length ? scanRow(lines[index + 1], header.state) : null
    const outsideMath = state.math === null && state.code === null && header.state.math === null && header.state.code === null
    if (outsideMath && header.cells && divider && isDivider(divider.cells) && header.cells.length === divider.cells.length) {
      flush()
      const rows = [header.cells]
      state = divider.state
      index++
      while (index + 1 < lines.length) {
        const next = scanRow(lines[index + 1], state)
        if (!next.cells || next.cells.length !== header.cells.length || next.state.math !== null || next.state.code !== null) break
        rows.push(next.cells)
        state = next.state
        index++
      }
      blocks.push({ type: 'table', rows })
    } else {
      text.push(lines[index]); state = header.state
    }
  }
  flush()
  return blocks
}
