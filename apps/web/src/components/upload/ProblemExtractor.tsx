/**
 * 题目提取器 V3
 * 
 * 左侧：PDF 原图预览 + 截图工具
 * 右侧：题目列表（支持编辑、合并、删除）
 * 
 * 设计原则：
 * - 显式操作：通过按钮而非拖拽触发编辑/合并
 * - 自动排序：题目按 section + number 自动排列
 * - 可撤销：所有操作支持撤销
 */

import { useState, useRef, useCallback, useMemo, useEffect } from 'react'
import { Button } from '../../ui/Button'
import { Chip } from '../../ui/Chip'
import { Sheet } from '../../ui/Sheet'
import type { ExtractedProblem } from '../../api/queries/ingest'
import { Latex } from '../common/Latex'

interface ProblemExtractorProps {
  pageImages: string[]
  problems: ExtractedProblem[]
  sourceName: string
  jobId: string
  onConfirm: (
    figures: Record<string, string[]>,
    problems: ExtractedProblem[],
    absorbedKeys: string[],
  ) => void
  onCancel: () => void
  isImporting?: boolean
}

/** 题目唯一标识 */
function problemKey(problem: { section?: string; number: string }): string {
  return `${problem.section || ''}||${problem.number}`
}

/** 题目标签显示 */
function problemLabel(problem: { section?: string; number: string }): string {
  return problem.section ? `「${problem.section} 第 ${problem.number} 题」` : `「第 ${problem.number} 题」`
}

/** 解析题号为数字用于排序 */
function parseNumber(num: string): number {
  const n = parseInt(num, 10)
  return isNaN(n) ? 0 : n
}

/** 按 section 出现顺序 + number 数值排序 */
function sortProblems(problems: ExtractedProblem[]): ExtractedProblem[] {
  // 收集 section 出现顺序
  const sectionOrder: string[] = []
  for (const p of problems) {
    const sec = p.section || ''
    if (!sectionOrder.includes(sec)) {
      sectionOrder.push(sec)
    }
  }
  
  return [...problems].sort((a, b) => {
    const secA = a.section || ''
    const secB = b.section || ''
    const orderA = sectionOrder.indexOf(secA)
    const orderB = sectionOrder.indexOf(secB)
    if (orderA !== orderB) return orderA - orderB
    return parseNumber(a.number) - parseNumber(b.number)
  })
}

// ==================== 渲染组件 ====================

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
    <table style={{ borderCollapse: 'collapse', margin: '8px 0', fontSize: 13 }}>
      <tbody>
        {data.map((row, i) => (
          <tr key={i}>
            {row.map((cell, j) => (
              <td key={j} style={{ border: '1px solid var(--line)', padding: '4px 8px', textAlign: 'center' }}>
                {cell ? <Latex value={cell === '…' || cell === '...' ? '…' : cell} mixed inline /> : null}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** 题干渲染器 */
function StemRenderer({ content }: { content: string }) {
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
  
  if (currentNonTable.length > 0) {
    result.push(<span key="text-end"><Latex value={currentNonTable.join('\n')} mixed /></span>)
  }
  if (currentTable.length > 0) {
    result.push(<SimpleTable key="table-end" content={currentTable.join('\n')} />)
  }
  
  return <span>{result}</span>
}

/** 截图缩略图 */
function CroppedThumbnail({
  dataUrl,
  onDelete,
  onAdd,
  showAddHint,
}: {
  dataUrl: string
  onDelete: () => void
  onAdd?: () => void
  showAddHint?: boolean
}) {
  return (
    <div
      onClick={onAdd}
      style={{
        position: 'relative',
        display: 'inline-block',
        cursor: onAdd ? 'pointer' : 'default',
        border: '2px solid var(--accent)',
        borderRadius: 'var(--radius-sm)',
        overflow: 'hidden',
        background: 'white',
      }}
    >
      <img
        src={dataUrl}
        alt="截图"
        draggable={false}
        style={{ display: 'block', maxWidth: 120, maxHeight: 80, objectFit: 'contain' }}
      />
      <button
        onClick={(e) => { e.stopPropagation(); onDelete() }}
        style={{
          position: 'absolute',
          top: 2,
          right: 2,
          width: 18,
          height: 18,
          borderRadius: '50%',
          background: 'var(--red)',
          color: 'white',
          border: 'none',
          cursor: 'pointer',
          fontSize: 12,
          lineHeight: 1,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
        }}
      >
        ×
      </button>
      {showAddHint && (
        <div
          style={{
            position: 'absolute',
            bottom: 0,
            left: 0,
            right: 0,
            background: 'rgba(0,0,0,0.6)',
            color: 'white',
            fontSize: 10,
            textAlign: 'center',
            padding: '2px 4px',
          }}
        >
          点击添加到题目
        </div>
      )}
    </div>
  )
}

// ==================== 编辑表单 ====================

interface EditFormData {
  section: string
  number: string
  stem: string
}

function EditForm({
  problem,
  figures,
  croppedImages,
  allSections,
  onSave,
  onCancel,
  onAddFigure,
  onRemoveFigure,
}: {
  problem: ExtractedProblem
  figures: Array<{ path: string; dataUrl: string }>
  croppedImages: Array<{ id: string; dataUrl: string }>
  allSections: string[]
  onSave: (data: EditFormData, newFigures: Array<{ path: string; dataUrl: string }>) => void
  onCancel: () => void
  onAddFigure: (imageId: string) => void
  onRemoveFigure: (index: number) => void
}) {
  const [section, setSection] = useState(problem.section || '')
  const [number, setNumber] = useState(problem.number)
  const [stem, setStem] = useState(problem.stem)
  const [localFigures, setLocalFigures] = useState(figures)
  const [showSectionDropdown, setShowSectionDropdown] = useState(false)

  const handleSave = () => {
    onSave({ section, number, stem }, localFigures)
  }

  const handleAddFromCropped = (img: { id: string; dataUrl: string }) => {
    setLocalFigures(prev => [...prev, { path: '', dataUrl: img.dataUrl }])
    onAddFigure(img.id)
  }

  const handleRemoveLocalFigure = (index: number) => {
    setLocalFigures(prev => prev.filter((_, i) => i !== index))
    onRemoveFigure(index)
  }

  return (
    <div style={{ padding: 'var(--space-3)', background: 'var(--surface-2)', borderRadius: 'var(--radius-md)', marginBottom: 'var(--space-2)' }}>
      <div style={{ fontSize: 14, fontWeight: 600, marginBottom: 'var(--space-3)' }}>编辑题目</div>
      
      {/* 大题名称 */}
      <div style={{ marginBottom: 'var(--space-3)' }}>
        <label style={{ display: 'block', fontSize: 12, color: 'var(--fg-2)', marginBottom: 4 }}>大题名称</label>
        <div style={{ position: 'relative' }}>
          <input
            type="text"
            value={section}
            onChange={(e) => setSection(e.target.value)}
            onFocus={() => setShowSectionDropdown(true)}
            onBlur={() => setTimeout(() => setShowSectionDropdown(false), 200)}
            placeholder="如：一、选择题"
            style={{
              width: '100%',
              padding: '6px 10px',
              border: '1px solid var(--line)',
              borderRadius: 'var(--radius-sm)',
              fontSize: 13,
              background: 'var(--surface)',
            }}
          />
          {showSectionDropdown && allSections.length > 0 && (
            <div style={{
              position: 'absolute',
              top: '100%',
              left: 0,
              right: 0,
              background: 'var(--surface)',
              border: '1px solid var(--line)',
              borderRadius: 'var(--radius-sm)',
              boxShadow: 'var(--shadow-md)',
              zIndex: 10,
              maxHeight: 150,
              overflow: 'auto',
            }}>
              {allSections.map(sec => (
                <div
                  key={sec}
                  onClick={() => { setSection(sec); setShowSectionDropdown(false) }}
                  style={{
                    padding: '6px 10px',
                    cursor: 'pointer',
                    fontSize: 13,
                    background: section === sec ? 'var(--accent-soft)' : 'transparent',
                  }}
                >
                  {sec || '(无大题)'}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* 题号 */}
      <div style={{ marginBottom: 'var(--space-3)' }}>
        <label style={{ display: 'block', fontSize: 12, color: 'var(--fg-2)', marginBottom: 4 }}>题号</label>
        <input
          type="text"
          value={number}
          onChange={(e) => setNumber(e.target.value)}
          placeholder="如：1"
          style={{
            width: 100,
            padding: '6px 10px',
            border: '1px solid var(--line)',
            borderRadius: 'var(--radius-sm)',
            fontSize: 13,
            background: 'var(--surface)',
          }}
        />
      </div>

      {/* 题干 */}
      <div style={{ marginBottom: 'var(--space-3)' }}>
        <label style={{ display: 'block', fontSize: 12, color: 'var(--fg-2)', marginBottom: 4 }}>题干</label>
        <textarea
          value={stem}
          onChange={(e) => setStem(e.target.value)}
          rows={6}
          style={{
            width: '100%',
            padding: '8px 10px',
            border: '1px solid var(--line)',
            borderRadius: 'var(--radius-sm)',
            fontSize: 13,
            fontFamily: 'inherit',
            resize: 'vertical',
            background: 'var(--surface)',
          }}
        />
      </div>

      {/* 配图 */}
      <div style={{ marginBottom: 'var(--space-3)' }}>
        <label style={{ display: 'block', fontSize: 12, color: 'var(--fg-2)', marginBottom: 4 }}>
          配图 {localFigures.length > 0 && `(${localFigures.length})`}
        </label>
        <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap', alignItems: 'flex-start' }}>
          {localFigures.map((fig, i) => (
            <div key={i} style={{ position: 'relative' }}>
              <img
                src={fig.dataUrl || `/${fig.path}`}
                alt={`配图${i + 1}`}
                style={{ maxWidth: 80, maxHeight: 60, border: '1px solid var(--line)', borderRadius: 'var(--radius-sm)' }}
              />
              <button
                onClick={() => handleRemoveLocalFigure(i)}
                style={{
                  position: 'absolute',
                  top: -6,
                  right: -6,
                  width: 16,
                  height: 16,
                  borderRadius: '50%',
                  background: 'var(--red)',
                  color: 'white',
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: 10,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                ×
              </button>
            </div>
          ))}
          {croppedImages.length > 0 && (
            <div style={{ display: 'flex', gap: 'var(--space-1)', flexWrap: 'wrap' }}>
              {croppedImages.map(img => (
                <div
                  key={img.id}
                  onClick={() => handleAddFromCropped(img)}
                  style={{
                    cursor: 'pointer',
                    opacity: 0.7,
                    transition: 'opacity 0.15s',
                    border: '2px dashed var(--accent)',
                    borderRadius: 'var(--radius-sm)',
                    padding: 2,
                  }}
                  title="点击添加此配图"
                >
                  <img src={img.dataUrl} alt="可添加" style={{ maxWidth: 60, maxHeight: 45 }} />
                </div>
              ))}
            </div>
          )}
        </div>
        {croppedImages.length > 0 && (
          <div style={{ fontSize: 11, color: 'var(--fg-3)', marginTop: 4 }}>
            点击左侧截图可添加为配图
          </div>
        )}
      </div>

      {/* 操作按钮 */}
      <div style={{ display: 'flex', gap: 'var(--space-2)', justifyContent: 'flex-end' }}>
        <Button size="sm" variant="ghost" onClick={onCancel}>取消</Button>
        <Button size="sm" onClick={handleSave}>保存</Button>
      </div>
    </div>
  )
}

// ==================== 题目卡片 ====================

function ProblemCard({
  problem,
  figures,
  isEditing,
  croppedImages,
  allSections,
  onEdit,
  onCancelEdit,
  onSaveEdit,
  onMerge,
  onDelete,
  onRemoveFigure,
  onAddFigure,
}: {
  problem: ExtractedProblem
  figures: Array<{ path: string; dataUrl: string }>
  isEditing: boolean
  croppedImages: Array<{ id: string; dataUrl: string }>
  allSections: string[]
  onEdit: () => void
  onCancelEdit: () => void
  onSaveEdit: (data: EditFormData, newFigures: Array<{ path: string; dataUrl: string }>) => void
  onMerge: () => void
  onDelete: () => void
  onRemoveFigure: (index: number) => void
  onAddFigure: (imageId: string) => void
}) {
  if (isEditing) {
    return (
      <EditForm
        problem={problem}
        figures={figures}
        croppedImages={croppedImages}
        allSections={allSections}
        onSave={onSaveEdit}
        onCancel={onCancelEdit}
        onAddFigure={onAddFigure}
        onRemoveFigure={onRemoveFigure}
      />
    )
  }

  return (
    <div
      style={{
        padding: 'var(--space-3)',
        border: '1px solid var(--line)',
        borderRadius: 'var(--radius-md)',
        background: 'var(--surface)',
        marginBottom: 'var(--space-2)',
      }}
    >
      {/* 题目头部 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 'var(--space-2)' }}>
        <span style={{ fontWeight: 600, fontSize: 14 }}>
          第 {problem.number} 题
        </span>
        {problem.letter && (
          <span style={{
            fontSize: 11,
            padding: '1px 6px',
            background: 'var(--accent-soft)',
            borderRadius: 'var(--radius-xs)',
            color: 'var(--accent)',
            fontWeight: 700,
          }}>
            {problem.letter} 组
          </span>
        )}
        {problem.has_figure && figures.length === 0 && (
          <span style={{ fontSize: 11, color: 'var(--orange)' }}>⚠️ 需要配图</span>
        )}
        {figures.length > 0 && (
          <span style={{ fontSize: 11, color: 'var(--green)' }}>✓ {figures.length}张配图</span>
        )}
        <span style={{ flex: 1 }} />
        <span style={{
          fontSize: 10,
          padding: '2px 6px',
          background: 'var(--surface-3)',
          borderRadius: 'var(--radius-xs)',
          color: 'var(--fg-3)',
        }}>
          草稿
        </span>
      </div>

      {/* 题干预览 */}
      <div style={{ fontSize: 13, lineHeight: 1.6, color: 'var(--fg)', marginBottom: 'var(--space-2)' }}>
        {problem.title && (
          <div style={{ textAlign: 'center', fontWeight: 700, fontSize: 14, marginBottom: 8 }}>
            {problem.title}
          </div>
        )}
        <div style={{ maxHeight: 120, overflow: 'hidden', position: 'relative' }}>
          <StemRenderer content={problem.stem} />
          <div style={{
            position: 'absolute',
            bottom: 0,
            left: 0,
            right: 0,
            height: 40,
            background: 'linear-gradient(transparent, var(--surface))',
          }} />
        </div>
      </div>

      {/* 配图预览 */}
      {figures.length > 0 && (
        <div style={{ display: 'flex', gap: 'var(--space-2)', marginBottom: 'var(--space-2)', flexWrap: 'wrap' }}>
          {figures.map((fig, i) => (
            <img
              key={i}
              src={fig.dataUrl || `/${fig.path}`}
              alt={`配图${i + 1}`}
              style={{ maxWidth: 80, maxHeight: 60, border: '1px solid var(--line)', borderRadius: 'var(--radius-sm)' }}
            />
          ))}
        </div>
      )}

      {/* 操作按钮 */}
      <div style={{ display: 'flex', gap: 'var(--space-2)', borderTop: '1px solid var(--line)', paddingTop: 'var(--space-2)' }}>
        <Button size="sm" variant="ghost" onClick={onEdit}>✏️ 编辑</Button>
        <Button size="sm" variant="ghost" onClick={onMerge}>🔗 合并到...</Button>
        <span style={{ flex: 1 }} />
        <Button size="sm" variant="ghost" onClick={onDelete} style={{ color: 'var(--red)' }}>🗑️ 删除</Button>
      </div>
    </div>
  )
}

// ==================== 合并对话框 ====================

function MergeDialog({
  sourceProblem,
  allProblems,
  onConfirm,
  onCancel,
}: {
  sourceProblem: ExtractedProblem
  allProblems: ExtractedProblem[]
  onConfirm: (targetKey: string) => void
  onCancel: () => void
}) {
  const [selectedKey, setSelectedKey] = useState<string | null>(null)
  const sourceKey = problemKey(sourceProblem)
  const otherProblems = allProblems.filter(p => problemKey(p) !== sourceKey)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
      <div style={{ fontSize: 14 }}>
        将 {problemLabel(sourceProblem)} 合并到：
      </div>

      <div style={{
        maxHeight: 300,
        overflow: 'auto',
        border: '1px solid var(--line)',
        borderRadius: 'var(--radius-sm)',
      }}>
        {otherProblems.map(p => {
          const key = problemKey(p)
          const isSelected = selectedKey === key
          return (
            <div
              key={key}
              onClick={() => setSelectedKey(key)}
              style={{
                padding: 'var(--space-2) var(--space-3)',
                cursor: 'pointer',
                background: isSelected ? 'var(--accent-soft)' : 'transparent',
                borderBottom: '1px solid var(--line)',
                display: 'flex',
                alignItems: 'center',
                gap: 'var(--space-2)',
              }}
            >
              <input
                type="radio"
                checked={isSelected}
                onChange={() => setSelectedKey(key)}
                style={{ margin: 0 }}
              />
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontWeight: 500, fontSize: 13 }}>
                  {p.section && <span style={{ color: 'var(--fg-2)' }}>{p.section} · </span>}
                  第 {p.number} 题
                </div>
                <div style={{
                  fontSize: 12,
                  color: 'var(--fg-3)',
                  whiteSpace: 'nowrap',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                }}>
                  {p.stem.slice(0, 60)}...
                </div>
              </div>
            </div>
          )
        })}
      </div>

      <div style={{ fontSize: 12, color: 'var(--fg-2)', background: 'var(--surface-2)', padding: 'var(--space-2)', borderRadius: 'var(--radius-sm)' }}>
        <div style={{ marginBottom: 4 }}>合并后：</div>
        <ul style={{ margin: 0, paddingLeft: 20 }}>
          <li>当前题的题干追加到目标题之后</li>
          <li>当前题的配图转移到目标题</li>
          <li>当前题将被删除</li>
        </ul>
      </div>

      <div style={{ display: 'flex', gap: 'var(--space-2)', justifyContent: 'flex-end' }}>
        <Button variant="ghost" onClick={onCancel}>取消</Button>
        <Button onClick={() => selectedKey && onConfirm(selectedKey)} disabled={!selectedKey}>
          确认合并
        </Button>
      </div>
    </div>
  )
}

// ==================== 主组件 ====================

export function ProblemExtractor({
  pageImages,
  problems,
  sourceName,
  jobId,
  onConfirm,
  onCancel,
  isImporting,
}: ProblemExtractorProps) {
  const [currentPage, setCurrentPage] = useState(0)

  // 题目列表（会被编辑/合并/删除修改）
  const [editedProblems, setEditedProblems] = useState<ExtractedProblem[]>(problems)
  // 配图管理
  const [figures, setFigures] = useState<Record<string, Array<{ path: string; dataUrl: string }>>>({})
  // 被删除/合并的题目 key
  const [absorbedKeys, setAbsorbedKeys] = useState<string[]>([])
  // 操作提示
  const [notice, setNotice] = useState<string | null>(null)

  // 操作历史（用于撤销）
  const [history, setHistory] = useState<Array<{
    problems: ExtractedProblem[]
    figures: Record<string, Array<{ path: string; dataUrl: string }>>
    absorbedKeys: string[]
  }>>([])

  // 编辑状态
  const [editingKey, setEditingKey] = useState<string | null>(null)
  // 合并对话框
  const [mergingProblem, setMergingProblem] = useState<ExtractedProblem | null>(null)

  // 截图相关
  const [isCropping, setIsCropping] = useState(false)
  const [cropStart, setCropStart] = useState<{ x: number; y: number } | null>(null)
  const [cropEnd, setCropEnd] = useState<{ x: number; y: number } | null>(null)
  const [croppedImages, setCroppedImages] = useState<Array<{ id: string; dataUrl: string }>>([])

  const imageRef = useRef<HTMLImageElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)

  // 识别结果变化时重置
  const problemsSignature = useMemo(
    () => problems.map(p => `${p.section}|${p.number}|${p.stem.length}`).join('::'),
    [problems],
  )
  useEffect(() => {
    setEditedProblems(problems)
    setAbsorbedKeys([])
    setNotice(null)
    setHistory([])
    setEditingKey(null)
    setMergingProblem(null)
  }, [problemsSignature])

  // 排序后的题目列表
  const sortedProblems = useMemo(() => sortProblems(editedProblems), [editedProblems])

  // 按大题分组
  const groupedProblems = useMemo(() => {
    const groups: Record<string, ExtractedProblem[]> = {}
    for (const p of sortedProblems) {
      const section = p.section || '其他'
      if (!groups[section]) groups[section] = []
      groups[section].push(p)
    }
    return groups
  }, [sortedProblems])

  // 所有大题名称（用于编辑时下拉选择）
  const allSections = useMemo(() => {
    const sections = new Set<string>()
    for (const p of editedProblems) {
      sections.add(p.section || '')
    }
    return Array.from(sections)
  }, [editedProblems])

  // 保存当前状态到历史
  const saveToHistory = useCallback(() => {
    setHistory(prev => [...prev, { problems: editedProblems, figures, absorbedKeys }])
  }, [editedProblems, figures, absorbedKeys])

  // 撤销
  const undo = useCallback(() => {
    if (history.length === 0) return
    const last = history[history.length - 1]
    setEditedProblems(last.problems)
    setFigures(last.figures)
    setAbsorbedKeys(last.absorbedKeys)
    setHistory(history.slice(0, -1))
    setNotice(`已撤销，还可撤销 ${history.length - 1} 步`)
  }, [history])

  // ========== 截图功能 ==========

  const startCropping = useCallback(() => {
    setIsCropping(true)
    setCropStart(null)
    setCropEnd(null)
  }, [])

  const cancelCropping = useCallback(() => {
    setIsCropping(false)
    setCropStart(null)
    setCropEnd(null)
  }, [])

  const handleMouseDown = useCallback((e: React.MouseEvent<HTMLImageElement>) => {
    if (!isCropping || !imageRef.current) return
    const rect = imageRef.current.getBoundingClientRect()
    setCropStart({ x: e.clientX - rect.left, y: e.clientY - rect.top })
    setCropEnd(null)
  }, [isCropping])

  const handleMouseMove = useCallback((e: React.MouseEvent<HTMLImageElement>) => {
    if (!isCropping || !cropStart || !imageRef.current) return
    const rect = imageRef.current.getBoundingClientRect()
    setCropEnd({
      x: Math.min(Math.max(e.clientX - rect.left, 0), rect.width),
      y: Math.min(Math.max(e.clientY - rect.top, 0), rect.height),
    })
  }, [isCropping, cropStart])

  const handleMouseUp = useCallback(() => {
    if (!isCropping || !cropStart || !cropEnd || !imageRef.current || !canvasRef.current) {
      setCropStart(null)
      return
    }

    const img = imageRef.current
    const rect = img.getBoundingClientRect()
    const scaleX = img.naturalWidth / rect.width
    const scaleY = img.naturalHeight / rect.height
    
    const x = Math.min(cropStart.x, cropEnd.x) * scaleX
    const y = Math.min(cropStart.y, cropEnd.y) * scaleY
    const w = Math.abs(cropEnd.x - cropStart.x) * scaleX
    const h = Math.abs(cropEnd.y - cropStart.y) * scaleY

    if (w < 10 || h < 10) {
      setCropStart(null)
      setCropEnd(null)
      return
    }

    const canvas = canvasRef.current
    canvas.width = w
    canvas.height = h
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    ctx.drawImage(img, x, y, w, h, 0, 0, w, h)
    const dataUrl = canvas.toDataURL('image/png')
    const id = `crop_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`
    
    setCroppedImages(prev => [...prev, { id, dataUrl }])
    setCropStart(null)
    setCropEnd(null)
    setIsCropping(false)
  }, [isCropping, cropStart, cropEnd])

  const deleteCroppedImage = useCallback((id: string) => {
    setCroppedImages(prev => prev.filter(img => img.id !== id))
  }, [])

  // ========== 题目操作 ==========

  const handleSaveEdit = useCallback((key: string, data: EditFormData, newFigures: Array<{ path: string; dataUrl: string }>) => {
    saveToHistory()
    
    const oldProblem = editedProblems.find(p => problemKey(p) === key)
    if (!oldProblem) return

    // 更新题目
    const updated: ExtractedProblem = {
      ...oldProblem,
      section: data.section,
      number: data.number,
      stem: data.stem,
    }
    
    setEditedProblems(prev => prev.map(p => problemKey(p) === key ? updated : p))
    
    // 更新配图（使用新的 key）
    const newKey = problemKey(updated)
    if (newKey !== key) {
      setFigures(prev => {
        const next = { ...prev }
        delete next[key]
        next[newKey] = newFigures
        return next
      })
    } else {
      setFigures(prev => ({ ...prev, [key]: newFigures }))
    }
    
    setEditingKey(null)
    setNotice(`已保存${problemLabel(updated)}`)
  }, [editedProblems, saveToHistory])

  const handleMerge = useCallback((sourceKey: string, targetKey: string) => {
    saveToHistory()
    
    const source = editedProblems.find(p => problemKey(p) === sourceKey)
    const target = editedProblems.find(p => problemKey(p) === targetKey)
    if (!source || !target) return

    // 合并题干
    const merged: ExtractedProblem = {
      ...target,
      stem: `${target.stem.trimEnd()}\n\n${source.stem.trimStart()}`,
      title: target.title || source.title,
      letter: target.letter || source.letter,
      sub_questions: [...(target.sub_questions || []), ...(source.sub_questions || [])],
      has_figure: target.has_figure || source.has_figure,
      figure_desc: target.figure_desc || source.figure_desc || null,
    }

    // 更新题目列表
    setEditedProblems(prev => prev.filter(p => problemKey(p) !== sourceKey).map(p => problemKey(p) === targetKey ? merged : p))

    // 合并配图
    setFigures(prev => {
      const targetFigs = prev[targetKey] || []
      const sourceFigs = prev[sourceKey] || []
      const next = { ...prev }
      delete next[sourceKey]
      next[targetKey] = [...targetFigs, ...sourceFigs]
      return next
    })

    setAbsorbedKeys(prev => [...prev, sourceKey])
    setMergingProblem(null)
    setNotice(`已将${problemLabel(source)}合并到${problemLabel(target)}`)
  }, [editedProblems, saveToHistory])

  const handleDelete = useCallback((key: string) => {
    const problem = editedProblems.find(p => problemKey(p) === key)
    if (!problem) return
    
    if (!window.confirm(`确定删除${problemLabel(problem)}？`)) return
    
    saveToHistory()
    setEditedProblems(prev => prev.filter(p => problemKey(p) !== key))
    setFigures(prev => {
      const next = { ...prev }
      delete next[key]
      return next
    })
    setAbsorbedKeys(prev => [...prev, key])
    setNotice(`已删除${problemLabel(problem)}`)
  }, [editedProblems, saveToHistory])

  // 从截图添加配图到编辑中的题目
  const handleAddFigureFromCropped = useCallback((imageId: string) => {
    setCroppedImages(prev => prev.filter(img => img.id !== imageId))
  }, [])

  // ========== 确认入库 ==========

  const handleConfirm = useCallback(() => {
    const figurePaths: Record<string, string[]> = {}
    for (const [key, figs] of Object.entries(figures)) {
      if (figs.length > 0) {
        figurePaths[key] = figs.map(f => f.path || f.dataUrl)
      }
    }
    onConfirm(figurePaths, sortedProblems, absorbedKeys)
  }, [figures, sortedProblems, absorbedKeys, onConfirm])

  // ========== 渲染 ==========

  const cropBox = cropStart && cropEnd ? {
    left: Math.min(cropStart.x, cropEnd.x),
    top: Math.min(cropStart.y, cropEnd.y),
    width: Math.abs(cropEnd.x - cropStart.x),
    height: Math.abs(cropEnd.y - cropStart.y),
  } : null

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      {/* 顶部标题 */}
      <div style={{ padding: 'var(--space-3)', borderBottom: '1px solid var(--line)' }}>
        <div style={{ fontSize: 18, fontWeight: 600 }}>📝 整卷入库</div>
        <div className="muted" style={{ fontSize: 13 }}>
          {sourceName} · {sortedProblems.length} 道题 · 编辑后确认入库
        </div>
      </div>

      {/* 主体内容 */}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', flex: 1, overflow: 'hidden' }}>
        {/* 左侧：PDF 预览 + 截图 */}
        <div style={{ borderRight: '1px solid var(--line)', display: 'flex', flexDirection: 'column', minHeight: 0 }}>
          {/* 页码切换 + 截图按钮 */}
          <div style={{ padding: 'var(--space-2)', borderBottom: '1px solid var(--line)', display: 'flex', gap: 'var(--space-2)', alignItems: 'center', flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', gap: 'var(--space-1)', flexWrap: 'wrap', flex: 1 }}>
              {pageImages.map((_, index) => (
                <Chip key={index} active={currentPage === index} onClick={() => setCurrentPage(index)}>
                  P{index + 1}
                </Chip>
              ))}
            </div>
            {isCropping ? (
              <Button size="sm" variant="secondary" onClick={cancelCropping}>取消截图</Button>
            ) : (
              <Button size="sm" onClick={startCropping}>✂️ 截取配图</Button>
            )}
          </div>

          {/* 图片预览区 */}
          <div style={{ flex: 1, minHeight: 0, overflow: 'auto', padding: 'var(--space-3)', position: 'relative' }}>
            {isCropping && (
              <div style={{
                position: 'absolute',
                top: 'var(--space-2)',
                left: '50%',
                transform: 'translateX(-50%)',
                background: 'var(--accent)',
                color: 'white',
                padding: '4px 12px',
                borderRadius: 'var(--radius-sm)',
                fontSize: 12,
                zIndex: 10,
              }}>
                拖动鼠标框选区域
              </div>
            )}
            <div style={{ position: 'relative', width: 'fit-content' }}>
              <img
                ref={imageRef}
                src={`/${pageImages[currentPage]}`}
                alt={`第 ${currentPage + 1} 页`}
                style={{
                  display: 'block',
                  maxWidth: '100%',
                  height: 'auto',
                  cursor: isCropping ? 'crosshair' : 'default',
                  userSelect: 'none',
                  border: isCropping ? '2px dashed var(--accent)' : 'none',
                }}
                onMouseDown={handleMouseDown}
                onMouseMove={handleMouseMove}
                onMouseUp={handleMouseUp}
                onMouseLeave={handleMouseUp}
                draggable={false}
              />
              {cropBox && cropBox.width > 5 && cropBox.height > 5 && (
                <div style={{
                  position: 'absolute',
                  left: cropBox.left,
                  top: cropBox.top,
                  width: cropBox.width,
                  height: cropBox.height,
                  border: '2px dashed var(--accent)',
                  background: 'rgba(59, 130, 246, 0.2)',
                  pointerEvents: 'none',
                }} />
              )}
            </div>
            <canvas ref={canvasRef} style={{ display: 'none' }} />
          </div>

          {/* 截图暂存区 */}
          <div style={{
            flexShrink: 0,
            maxHeight: 150,
            overflow: 'auto',
            padding: 'var(--space-3)',
            borderTop: '1px solid var(--line)',
            background: 'var(--surface-2)',
          }}>
            <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 'var(--space-2)' }}>
              已截取 {croppedImages.length} 张配图
              <span style={{ color: 'var(--fg-3)', fontWeight: 400 }}>
                （点击题目「编辑」后可添加配图）
              </span>
            </div>
            {croppedImages.length > 0 ? (
              <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
                {croppedImages.map(img => (
                  <CroppedThumbnail
                    key={img.id}
                    dataUrl={img.dataUrl}
                    onDelete={() => deleteCroppedImage(img.id)}
                  />
                ))}
              </div>
            ) : (
              <div style={{ fontSize: 12, color: 'var(--fg-3)' }}>
                点击「截取配图」后框选试卷图片
              </div>
            )}
          </div>
        </div>

        {/* 右侧：题目列表 */}
        <div style={{ display: 'flex', flexDirection: 'column', overflow: 'hidden', minHeight: 0 }}>
          {/* 操作栏 */}
          <div style={{ padding: 'var(--space-2)', borderBottom: '1px solid var(--line)', display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap', alignItems: 'center' }}>
            <span style={{ fontSize: 12, color: 'var(--fg-3)' }}>
              共 {sortedProblems.length} 题 · 按题号自动排序
            </span>
            {notice && (
              <span style={{ fontSize: 12, color: 'var(--green)' }}>{notice}</span>
            )}
            <span style={{ flex: 1 }} />
            {history.length > 0 && (
              <Button size="sm" variant="ghost" onClick={undo} disabled={isImporting}>
                ↩ 撤销（{history.length}）
              </Button>
            )}
          </div>

          {/* 题目列表 */}
          <div style={{ flex: 1, minHeight: 0, overflow: 'auto', padding: 'var(--space-3)' }}>
            {Object.entries(groupedProblems).map(([section, sectionProblems]) => (
              <div key={section} style={{ marginBottom: 'var(--space-4)' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--space-2)' }}>
                  <div style={{ fontSize: 14, fontWeight: 600, color: 'var(--fg-2)' }}>{section}</div>
                  <span style={{ fontSize: 11, color: 'var(--fg-3)' }}>{sectionProblems.length} 题</span>
                </div>
                {sectionProblems.map(problem => {
                  const key = problemKey(problem)
                  return (
                    <ProblemCard
                      key={key}
                      problem={problem}
                      figures={figures[key] || []}
                      isEditing={editingKey === key}
                      croppedImages={croppedImages}
                      allSections={allSections}
                      onEdit={() => setEditingKey(key)}
                      onCancelEdit={() => setEditingKey(null)}
                      onSaveEdit={(data, figs) => handleSaveEdit(key, data, figs)}
                      onMerge={() => setMergingProblem(problem)}
                      onDelete={() => handleDelete(key)}
                      onRemoveFigure={(i) => {
                        setFigures(prev => ({
                          ...prev,
                          [key]: (prev[key] || []).filter((_, idx) => idx !== i),
                        }))
                      }}
                      onAddFigure={handleAddFigureFromCropped}
                    />
                  )
                })}
              </div>
            ))}
          </div>

          {/* 底部统计 */}
          <div style={{
            padding: 'var(--space-3)',
            borderTop: '1px solid var(--line)',
            background: 'var(--surface-2)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            gap: 'var(--space-4)',
          }}>
            <div style={{ textAlign: 'center' }}>
              <div style={{ fontSize: 24, fontWeight: 700, color: 'var(--accent)' }}>
                {sortedProblems.length}
              </div>
              <div className="muted" style={{ fontSize: 12 }}>道题整卷入库</div>
            </div>
            <div style={{ display: 'flex', gap: 'var(--space-2)' }}>
              <Button onClick={handleConfirm} disabled={sortedProblems.length === 0 || isImporting}>
                {isImporting ? '入库中...' : '整卷入库'}
              </Button>
              <Button variant="ghost" onClick={onCancel} disabled={isImporting}>
                取消
              </Button>
            </div>
          </div>
        </div>
      </div>

      {/* 合并对话框 */}
      <Sheet
        open={Boolean(mergingProblem)}
        title="合并题目"
        onClose={() => setMergingProblem(null)}
      >
        {mergingProblem && (
          <MergeDialog
            sourceProblem={mergingProblem}
            allProblems={sortedProblems}
            onConfirm={(targetKey) => handleMerge(problemKey(mergingProblem), targetKey)}
            onCancel={() => setMergingProblem(null)}
          />
        )}
      </Sheet>
    </div>
  )
}
