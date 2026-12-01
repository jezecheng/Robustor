/**
 * 指定错题选择器 V2
 * 
 * 左侧：PDF 原图预览 + 截图工具
 * 右侧：题目列表（支持拖拽添加配图）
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

/** Markdown 表格的 |---| 分隔行，只用于排版，不展示。 */
function isDividerRow(cells: string[]): boolean {
  return cells.length > 0 && cells.every(cell => /^:?-{2,}:?$/.test(cell))
}

/** 渲染简单文本表格；单元格里的 $...$ 公式交给 Latex 混排渲染 */
function SimpleTable({ content }: { content: string }) {
  // 解析 |x|...|y|...| 格式的表格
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
    <table style={{ 
      borderCollapse: 'collapse', 
      margin: '8px 0',
      fontSize: 13,
    }}>
      <tbody>
        {data.map((row, i) => (
          <tr key={i}>
            {row.map((cell, j) => (
              <td 
                key={j} 
                style={{ 
                  border: '1px solid var(--line)', 
                  padding: '4px 8px',
                  textAlign: 'center',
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

/** 检测是否是表格格式 */
function isTableFormat(text: string): boolean {
  const lines = text.trim().split('\n')
  // 至少两行，每行都有多个 |
  return lines.length >= 2 && lines.every(line => (line.match(/\|/g) || []).length >= 2)
}

/** 渲染 LaTeX 题干 */
function StemRenderer({ content }: { content: string }) {
  // 预处理：将 \\n 和 \n 统一转换
  const processed = content.replace(/\\n/g, '\n')
  
  // 检测是否包含表格（|x|...|格式）
  const tableMatch = processed.match(/(\|[^|\n]+\|[^|\n]*\|[\s\S]*?\|[^|\n]+\|)/g)
  
  // 分割内容：表格和非表格部分
  const renderContent = () => {
    // 先尝试分离表格部分
    const lines = processed.split('\n')
    const result: JSX.Element[] = []
    let currentNonTable: string[] = []
    let currentTable: string[] = []
    let inTable = false
    
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i]
      const hasMultiplePipes = (line.match(/\|/g) || []).length >= 2
      
      if (hasMultiplePipes) {
        // 如果之前有非表格内容，先渲染
        if (currentNonTable.length > 0) {
          result.push(
            <span key={`text-${i}`}>
              <Latex value={currentNonTable.join('\n')} mixed />
            </span>
          )
          currentNonTable = []
        }
        currentTable.push(line)
        inTable = true
      } else {
        // 如果之前有表格内容，先渲染
        if (currentTable.length > 0) {
          result.push(<SimpleTable key={`table-${i}`} content={currentTable.join('\n')} />)
          currentTable = []
        }
        currentNonTable.push(line)
        inTable = false
      }
    }
    
    // 处理剩余内容
    if (currentNonTable.length > 0) {
      result.push(
        <span key="text-end">
          <Latex value={currentNonTable.join('\n')} mixed />
        </span>
      )
    }
    if (currentTable.length > 0) {
      result.push(<SimpleTable key="table-end" content={currentTable.join('\n')} />)
    }
    
    return result
  }
  
  return <span>{renderContent()}</span>
}

/** 截图缩略图（可拖拽） */
function CroppedThumbnail({
  dataUrl,
  onDelete,
  onDragStart,
  onDragEnd,
}: {
  dataUrl: string
  onDelete: () => void
  onDragStart: (e: React.DragEvent) => void
  onDragEnd: () => void
}) {
  return (
    <div
      draggable
      onDragStart={onDragStart}
      onDragEnd={onDragEnd}
      style={{
        position: 'relative',
        display: 'inline-block',
        cursor: 'grab',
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
        style={{ display: 'block', maxWidth: 150, maxHeight: 100, objectFit: 'contain' }}
      />
      <button
        onClick={(e) => {
          e.stopPropagation()
          onDelete()
        }}
        style={{
          position: 'absolute',
          top: 2,
          right: 2,
          width: 20,
          height: 20,
          borderRadius: '50%',
          background: 'var(--red)',
          color: 'white',
          border: 'none',
          cursor: 'pointer',
          fontSize: 14,
          lineHeight: 1,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
        }}
      >
        ×
      </button>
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
        拖到右侧题目
      </div>
    </div>
  )
}

/** 同一份卷子每道大题会重新编号，题号本身不唯一；用「大题 + 题号」作为唯一标识。 */
function problemKey(problem: { section?: string; number: string }): string {
  return `${problem.section || ''}||${problem.number}`
}

/** 弹窗/提示里展示题目时带上大题，避免同号题混淆。 */
function problemLabel(problem: { section?: string; number: string }): string {
  return problem.section ? `「${problem.section} 第 ${problem.number} 题」` : `「第 ${problem.number} 题」`
}

/** 拖拽载荷：待选区截图 / 题目已挂配图 / 整道题（用于拖拽排序或合并） */
type DragPayload =
  | { kind: 'crop'; id: string }
  | { kind: 'figure'; problemKey: string; index: number }
  | { kind: 'problem'; key: string }

/** 插空位置：题目之前或之后 */
type DropSlot = { key: string; position: 'before' | 'after' }

/** 拖拽手柄组件 */
function DragHandle({ onMouseDown }: { onMouseDown: (e: React.MouseEvent) => void }) {
  return (
    <div
      onMouseDown={onMouseDown}
      style={{
        cursor: 'grab',
        padding: '4px 2px',
        marginRight: 4,
        color: 'var(--fg-3)',
        userSelect: 'none',
        display: 'flex',
        alignItems: 'center',
      }}
      title="拖动排序"
    >
      <svg width="12" height="16" viewBox="0 0 12 16" fill="currentColor">
        <circle cx="3" cy="3" r="1.5" />
        <circle cx="9" cy="3" r="1.5" />
        <circle cx="3" cy="8" r="1.5" />
        <circle cx="9" cy="8" r="1.5" />
        <circle cx="3" cy="13" r="1.5" />
        <circle cx="9" cy="13" r="1.5" />
      </svg>
    </div>
  )
}

/** 题目卡片（支持拖拽放置） */
function ProblemCard({
  problem,
  figures,
  onRemoveFigure,
  onDropCrop,
  onDropSlot,
  onMerge,
  isDragOverCrop,
  dropSlotPosition,
  onDragEnter,
  onDragLeave,
  onDragOver,
  onCardDragStart,
  onCardDragEnd,
  onFigureDragStart,
  onFigureDragEnd,
  isDragging,
}: {
  problem: ExtractedProblem
  figures: Array<{ path: string; dataUrl: string }>
  onRemoveFigure: (index: number) => void
  onDropCrop: () => void
  onDropSlot: (position: 'before' | 'after') => void
  onMerge: () => void
  isDragOverCrop: boolean
  dropSlotPosition: 'before' | 'after' | 'merge' | null
  onDragEnter: (e: React.DragEvent) => void
  onDragLeave: (e: React.DragEvent) => void
  onDragOver: (e: React.DragEvent) => void
  onCardDragStart: (e: React.DragEvent) => void
  onCardDragEnd: () => void
  onFigureDragStart: (e: React.DragEvent, index: number) => void
  onFigureDragEnd: () => void
  isDragging: boolean
}) {
  const cardRef = useRef<HTMLDivElement>(null)

  return (
    <div style={{ position: 'relative' }}>
      {/* 上方插空指示器 */}
      {dropSlotPosition === 'before' && (
        <div
          style={{
            position: 'absolute',
            top: -4,
            left: 0,
            right: 0,
            height: 4,
            background: 'var(--accent)',
            borderRadius: 2,
            zIndex: 10,
          }}
        />
      )}
      
      <div
        ref={cardRef}
        draggable
        onDragStart={onCardDragStart}
        onDragEnd={onCardDragEnd}
        onDragOver={(e) => {
          e.preventDefault()
          onDragOver(e)
        }}
        onDragEnter={onDragEnter}
        onDragLeave={onDragLeave}
        onDrop={(e) => {
          e.preventDefault()
          if (dropSlotPosition === 'before') {
            onDropSlot('before')
          } else if (dropSlotPosition === 'after') {
            onDropSlot('after')
          } else if (dropSlotPosition === 'merge') {
            onMerge()
          } else if (isDragOverCrop) {
            onDropCrop()
          }
        }}
        style={{
          padding: 'var(--space-3)',
          border: dropSlotPosition === 'merge' 
            ? '2px dashed var(--orange)' 
            : isDragOverCrop 
              ? '2px dashed var(--accent)' 
              : '1px solid var(--line)',
          borderRadius: 'var(--radius-md)',
          background: dropSlotPosition === 'merge'
            ? 'var(--orange-soft, #fff7ed)'
            : isDragOverCrop 
              ? 'var(--accent-soft)' 
              : 'var(--surface)',
          marginBottom: 'var(--space-2)',
          transition: 'all 0.15s',
          opacity: isDragging ? 0.5 : 1,
        }}
      >
        <div style={{ display: 'flex', gap: 'var(--space-2)', alignItems: 'flex-start' }}>
          {/* 拖拽手柄 */}
          <DragHandle onMouseDown={() => {}} />
          
          <div style={{ flex: 1, minWidth: 0 }}>
            {/* 题目头部 */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 4 }}>
              <span style={{ fontWeight: 600 }}>
                {(problem.sub_questions || []).length > 0 ? '母题' : `${problem.number}.`}
              </span>
              {problem.letter && (
                <span
                  style={{
                    fontSize: 11,
                    padding: '1px 6px',
                    background: 'var(--accent-soft)',
                    borderRadius: 'var(--radius-xs)',
                    color: 'var(--accent)',
                    fontWeight: 700,
                  }}
                >
                  {problem.letter} 组
                </span>
              )}
              <span
                style={{
                  fontSize: 11,
                  padding: '1px 6px',
                  background: 'var(--surface-3)',
                  borderRadius: 'var(--radius-xs)',
                  color: 'var(--fg-2)',
                }}
              >
                {problem.section || '题目'}
              </span>
              {problem.has_figure && figures.length === 0 && (
                <span style={{ fontSize: 11, color: 'var(--orange)' }}>⚠️ 需要配图</span>
              )}
              {figures.length > 0 && (
                <span style={{ fontSize: 11, color: 'var(--green)' }}>✓ {figures.length}张配图</span>
              )}
            </div>

            {/* 题干 */}
            <div
              style={{
                fontSize: 13,
                lineHeight: 1.6,
                color: 'var(--fg)',
                wordBreak: 'break-word',
              }}
              onClick={(e) => e.stopPropagation()}
            >
              {problem.title && (
                <div
                  style={{
                    textAlign: 'center',
                    fontWeight: 700,
                    fontSize: 14,
                    margin: '4px 0 8px',
                  }}
                >
                  {problem.title}
                </div>
              )}
              {problem.stem && <StemRenderer content={problem.stem} />}
              {(problem.sub_questions || []).length > 0 && (
                <div style={{ marginTop: 8, display: 'grid', gap: 8 }}>
                  {problem.sub_questions?.map((question, index) => (
                    <div key={`${question.number}-${index}`}>
                      <div style={{ fontWeight: 600 }}>
                        {question.number ? `${question.number}. ` : ''}
                        <StemRenderer content={question.stem} />
                      </div>
                      {(question.options || []).map((option, optionIndex) => (
                        <div key={optionIndex} style={{ fontWeight: 700, paddingLeft: 12 }}>
                          <StemRenderer content={option} />
                        </div>
                      ))}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 配图描述提示 */}
            {problem.has_figure && problem.figure_desc && figures.length === 0 && (
              <div
                style={{
                  marginTop: 'var(--space-2)',
                  padding: 'var(--space-2)',
                  background: 'var(--orange-soft)',
                  borderRadius: 'var(--radius-sm)',
                  fontSize: 12,
                  color: 'var(--orange)',
                }}
              >
                📍 配图位置提示：{problem.figure_desc}
              </div>
            )}

            {/* 配图预览 */}
            {figures.length > 0 && (
              <div
                style={{
                  display: 'flex',
                  gap: 'var(--space-2)',
                  marginTop: 'var(--space-2)',
                  flexWrap: 'wrap',
                }}
                onClick={(e) => e.stopPropagation()}
              >
                {figures.map((fig, i) => (
                  <div
                    key={i}
                    draggable
                    onDragStart={(e) => {
                      e.stopPropagation()
                      onFigureDragStart(e, i)
                    }}
                    onDragEnd={(e) => {
                      e.stopPropagation()
                      onFigureDragEnd()
                    }}
                    style={{
                      position: 'relative',
                      maxWidth: 120,
                      border: '1px solid var(--line)',
                      borderRadius: 'var(--radius-sm)',
                      overflow: 'hidden',
                      background: 'white',
                      cursor: 'grab',
                    }}
                  >
                    <img
                      src={fig.dataUrl}
                      alt={`配图${i + 1}`}
                      draggable={false}
                      style={{ display: 'block', maxWidth: '100%', maxHeight: 80, objectFit: 'contain' }}
                    />
                    <button
                      onClick={(e) => {
                        e.stopPropagation()
                        onRemoveFigure(i)
                      }}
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
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
        
        {/* 合并提示 */}
        {dropSlotPosition === 'merge' && (
          <div
            style={{
              marginTop: 'var(--space-2)',
              padding: 'var(--space-2)',
              background: 'var(--orange)',
              color: 'white',
              borderRadius: 'var(--radius-sm)',
              fontSize: 12,
              textAlign: 'center',
            }}
          >
            松开合并到此题
          </div>
        )}
      </div>
      
      {/* 下方插空指示器 */}
      {dropSlotPosition === 'after' && (
        <div
          style={{
            position: 'absolute',
            bottom: 4,
            left: 0,
            right: 0,
            height: 4,
            background: 'var(--accent)',
            borderRadius: 2,
            zIndex: 10,
          }}
        />
      )}
    </div>
  )
}

/** 主组件 */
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

  // 配图管理：题目唯一标识（大题+题号）-> [{path, dataUrl}]
  const [figures, setFigures] = useState<Record<string, Array<{ path: string; dataUrl: string }>>>({})

  // 拖拽合并后的题目列表（初始等于识别结果）
  const [mergedProblems, setMergedProblems] = useState<ExtractedProblem[]>(problems)
  // 被合并掉的题目唯一标识（大题+题号），入库时删除对应草稿
  const [absorbedKeys, setAbsorbedKeys] = useState<string[]>([])
  const [mergeNotice, setMergeNotice] = useState<string | null>(null)

  // 合并操作历史，用于逐步回退
  const [mergeHistory, setMergeHistory] = useState<
    Array<{
      problems: ExtractedProblem[]
      figures: Record<string, Array<{ path: string; dataUrl: string }>>
      absorbedKeys: string[]
    }>
  >([])

  // 待确认的合并操作（拖拽放下后弹窗确认），存的是题目唯一标识
  const [pendingMerge, setPendingMerge] = useState<{ sourceKey: string; targetKey: string } | null>(null)

  // 识别结果真正变化时才重置合并状态（避免轮询刷新清空已做的合并）
  const problemsSignature = useMemo(
    () => problems.map((p) => `${p.section}|${p.number}|${p.stem.length}`).join('::'),
    [problems],
  )
  useEffect(() => {
    setMergedProblems(problems)
    setAbsorbedKeys([])
    setMergeNotice(null)
    setMergeHistory([])
    setPendingMerge(null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [problemsSignature])
  
  // 截图模式
  const [isCropping, setIsCropping] = useState(false)
  const [cropStart, setCropStart] = useState<{ x: number; y: number } | null>(null)
  const [cropEnd, setCropEnd] = useState<{ x: number; y: number } | null>(null)
  
  // 已截取的图片列表
  const [croppedImages, setCroppedImages] = useState<Array<{ id: string; dataUrl: string }>>([])
  
  // 拖拽状态
  const [dragPayload, setDragPayload] = useState<DragPayload | null>(null)
  const [isDragOverStaging, setIsDragOverStaging] = useState(false)
  // 拖拽排序/合并时的目标位置
  const [dropTarget, setDropTarget] = useState<{ key: string; position: 'before' | 'after' | 'merge' } | null>(null)
  // 拖拽截图到题目
  const [dragOverCropTarget, setDragOverCropTarget] = useState<string | null>(null)
  // 当前正在拖拽的题目 key
  const [draggingProblemKey, setDraggingProblemKey] = useState<string | null>(null)
  
  const imageRef = useRef<HTMLImageElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)

  // 按大题分组
  const groupedProblems = useMemo(() => {
    const groups: Record<string, ExtractedProblem[]> = {}
    for (const p of mergedProblems) {
      const section = p.section || '其他'
      if (!groups[section]) groups[section] = []
      groups[section].push(p)
    }
    return groups
  }, [mergedProblems])

  // 开始截图
  const startCropping = useCallback(() => {
    setIsCropping(true)
    setCropStart(null)
    setCropEnd(null)
  }, [])

  // 取消截图模式
  const cancelCropping = useCallback(() => {
    setIsCropping(false)
    setCropStart(null)
    setCropEnd(null)
  }, [])

  // 鼠标事件处理截图
  const handleMouseDown = useCallback((e: React.MouseEvent<HTMLImageElement>) => {
    if (!isCropping || !imageRef.current) return
    const rect = imageRef.current.getBoundingClientRect()
    setCropStart({
      x: e.clientX - rect.left,
      y: e.clientY - rect.top,
    })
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
    
    // 计算裁剪区域（相对于原图）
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

    // 裁剪图片
    const canvas = canvasRef.current
    canvas.width = w
    canvas.height = h
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    ctx.drawImage(img, x, y, w, h, 0, 0, w, h)
    
    const dataUrl = canvas.toDataURL('image/png')
    const id = `crop_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`
    
    setCroppedImages((prev) => [...prev, { id, dataUrl }])
    setCropStart(null)
    setCropEnd(null)
    setIsCropping(false)
  }, [isCropping, cropStart, cropEnd])

  // 删除截图
  const deleteCroppedImage = useCallback((id: string) => {
    setCroppedImages((prev) => prev.filter((img) => img.id !== id))
  }, [])

  // 拖拽开始（待选区截图）
  const handleDragStart = useCallback((e: React.DragEvent, imageId: string) => {
    setDragPayload({ kind: 'crop', id: imageId })
    e.dataTransfer.setData('text/plain', imageId)
    e.dataTransfer.effectAllowed = 'move'
  }, [])

  // 拖拽开始（题目已挂配图）——阻止冒泡，避免被识别成整题拖拽
  const handleFigureDragStart = useCallback((e: React.DragEvent, key: string, index: number) => {
    e.stopPropagation()
    setDragPayload({ kind: 'figure', problemKey: key, index })
    e.dataTransfer.setData('text/plain', `figure:${key}:${index}`)
    e.dataTransfer.effectAllowed = 'move'
  }, [])

  // 拖拽开始（整道题，用于排序或合并）
  const handleProblemDragStart = useCallback((e: React.DragEvent, key: string) => {
    setDragPayload({ kind: 'problem', key })
    setDraggingProblemKey(key)
    e.dataTransfer.setData('text/plain', `problem:${key}`)
    e.dataTransfer.effectAllowed = 'move'
  }, [])

  // 移动题目到新位置
  const moveProblem = useCallback((sourceKey: string, targetKey: string, position: 'before' | 'after') => {
    if (sourceKey === targetKey) return
    const sourceIdx = mergedProblems.findIndex((p) => problemKey(p) === sourceKey)
    const targetIdx = mergedProblems.findIndex((p) => problemKey(p) === targetKey)
    if (sourceIdx === -1 || targetIdx === -1) return

    const next = [...mergedProblems]
    const [moved] = next.splice(sourceIdx, 1)
    
    // 计算新位置（考虑删除后的索引变化）
    let newIdx = targetIdx
    if (sourceIdx < targetIdx) {
      newIdx = targetIdx - 1
    }
    if (position === 'after') {
      newIdx += 1
    }
    
    next.splice(newIdx, 0, moved)
    setMergedProblems(next)
    setMergeNotice(`已移动${problemLabel(moved)}`)
  }, [mergedProblems])

  // 合并两道题：后题题干追加到前题之后，保留前题的题号/大题/页码
  const mergeProblem = useCallback((sourceKey: string, targetKey: string) => {
    if (sourceKey === targetKey) return
    const sourceIdx = mergedProblems.findIndex((p) => problemKey(p) === sourceKey)
    const targetIdx = mergedProblems.findIndex((p) => problemKey(p) === targetKey)
    if (sourceIdx === -1 || targetIdx === -1) return

    const earlierIdx = Math.min(sourceIdx, targetIdx)
    const laterIdx = Math.max(sourceIdx, targetIdx)
    const earlier = mergedProblems[earlierIdx]
    const later = mergedProblems[laterIdx]
    const earlierKey = problemKey(earlier)
    const laterKey = problemKey(later)

    const merged: ExtractedProblem = {
      ...earlier,
      stem: `${earlier.stem.trimEnd()}\n\n${later.stem.trimStart()}`,
      title: earlier.title || later.title,
      letter: earlier.letter || later.letter,
      sub_questions: [
        ...(earlier.sub_questions || []),
        ...(later.sub_questions || []),
      ],
      has_figure: earlier.has_figure || later.has_figure,
      figure_desc: earlier.figure_desc || later.figure_desc || null,
    }
    const next = [...mergedProblems]
    next[earlierIdx] = merged
    next.splice(laterIdx, 1)

    // 记录合并前状态，供撤销使用
    setMergeHistory((prev) => [
      ...prev,
      { problems: mergedProblems, figures, absorbedKeys },
    ])
    setMergedProblems(next)

    // 配图：后题配图追加到前题题号下
    setFigures((prev) => {
      const earlierFigs = prev[earlierKey] || []
      const laterFigs = prev[laterKey] || []
      if (earlierFigs.length === 0 && laterFigs.length === 0) return prev
      const nextFigs = { ...prev, [earlierKey]: [...earlierFigs, ...laterFigs] }
      delete nextFigs[laterKey]
      return nextFigs
    })

    setAbsorbedKeys((prev) => [...prev, laterKey])
    setMergeNotice(`已把${problemLabel(later)}合并到${problemLabel(earlier)}之后，入库时生效`)
  }, [mergedProblems, figures, absorbedKeys])

  // 撤销最近一次合并
  const undoLastMerge = useCallback(() => {
    if (mergeHistory.length === 0) return
    const last = mergeHistory[mergeHistory.length - 1]
    setMergedProblems(last.problems)
    setFigures(last.figures)
    setAbsorbedKeys(last.absorbedKeys)
    setMergeHistory(mergeHistory.slice(0, -1))
    setMergeNotice(
      mergeHistory.length > 1
        ? `已撤销最近一次合并，还可撤销 ${mergeHistory.length - 1} 步`
        : '已撤销合并',
    )
  }, [mergeHistory])

  // 待确认合并的先后两道题（按当前展示顺序）
  const pendingMergePair = useMemo(() => {
    if (!pendingMerge) return null
    const sourceIdx = mergedProblems.findIndex((p) => problemKey(p) === pendingMerge.sourceKey)
    const targetIdx = mergedProblems.findIndex((p) => problemKey(p) === pendingMerge.targetKey)
    if (sourceIdx === -1 || targetIdx === -1) return null
    const earlierIdx = Math.min(sourceIdx, targetIdx)
    const laterIdx = Math.max(sourceIdx, targetIdx)
    return {
      earlier: mergedProblems[earlierIdx],
      later: mergedProblems[laterIdx],
    }
  }, [pendingMerge, mergedProblems])

  const confirmPendingMerge = useCallback(() => {
    if (!pendingMerge) return
    mergeProblem(pendingMerge.sourceKey, pendingMerge.targetKey)
    setPendingMerge(null)
  }, [pendingMerge, mergeProblem])

  // 拖拽结束（含取消），复位拖拽状态
  const handleDragEnd = useCallback(() => {
    setDragPayload(null)
    setDropTarget(null)
    setDragOverCropTarget(null)
    setDraggingProblemKey(null)
    setIsDragOverStaging(false)
  }, [])

  // 计算拖拽悬停在题目上时的目标位置
  const handleProblemDragOver = useCallback((e: React.DragEvent, targetKey: string) => {
    if (!dragPayload) return
    
    // 截图拖拽
    if (dragPayload.kind === 'crop') {
      setDragOverCropTarget(targetKey)
      setDropTarget(null)
      return
    }
    
    // 题目拖拽：根据鼠标位置判断是插空还是合并
    if (dragPayload.kind === 'problem' && dragPayload.key !== targetKey) {
      const rect = e.currentTarget.getBoundingClientRect()
      const y = e.clientY - rect.top
      const height = rect.height
      const ratio = y / height
      
      // 上方 25%：插到前面
      // 下方 25%：插到后面
      // 中间 50%：合并（按住 Shift 强制合并）
      if (ratio < 0.25) {
        setDropTarget({ key: targetKey, position: 'before' })
      } else if (ratio > 0.75) {
        setDropTarget({ key: targetKey, position: 'after' })
      } else if (e.shiftKey) {
        setDropTarget({ key: targetKey, position: 'merge' })
      } else {
        // 中间区域默认也是插到后面，按 Shift 才合并
        setDropTarget({ key: targetKey, position: 'after' })
      }
      setDragOverCropTarget(null)
    }
  }, [dragPayload])

  // 放置截图到题目
  const handleDropCrop = useCallback((targetKey: string) => {
    if (dragPayload?.kind !== 'crop') return

    const image = croppedImages.find((img) => img.id === dragPayload.id)
    if (!image) return

    // 添加到题目
    setFigures((prev) => ({
      ...prev,
      [targetKey]: [
        ...(prev[targetKey] || []),
        { path: '', dataUrl: image.dataUrl },
      ],
    }))

    // 从截图列表移除
    setCroppedImages((prev) => prev.filter((img) => img.id !== dragPayload.id))
    handleDragEnd()
  }, [dragPayload, croppedImages, handleDragEnd])

  // 放置题目到插空位置
  const handleDropSlot = useCallback((targetKey: string, position: 'before' | 'after') => {
    if (dragPayload?.kind !== 'problem') return
    moveProblem(dragPayload.key, targetKey, position)
    handleDragEnd()
  }, [dragPayload, moveProblem, handleDragEnd])

  // 合并题目
  const handleMerge = useCallback((targetKey: string) => {
    if (dragPayload?.kind !== 'problem') return
    if (dragPayload.key !== targetKey) {
      setPendingMerge({ sourceKey: dragPayload.key, targetKey })
    }
    handleDragEnd()
  }, [dragPayload, handleDragEnd])

  // 配图拖回待选区
  const handleDropToStaging = useCallback(() => {
    if (dragPayload?.kind !== 'figure') return

    const { problemKey: key, index } = dragPayload
    const fig = figures[key]?.[index]
    if (fig?.dataUrl) {
      setCroppedImages((prev) => [
        ...prev,
        { id: `crop_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`, dataUrl: fig.dataUrl },
      ])
      setFigures((prev) => ({
        ...prev,
        [key]: (prev[key] || []).filter((_, i) => i !== index),
      }))
    }
    setDragPayload(null)
    setIsDragOverStaging(false)
    setDropTarget(null)
    setDragOverCropTarget(null)
  }, [dragPayload, figures])

  // 删除题目配图
  const removeFigure = useCallback((key: string, index: number) => {
    setFigures((prev) => {
      const current = prev[key] || []
      return {
        ...prev,
        [key]: current.filter((_, i) => i !== index),
      }
    })
  }, [])

  const handleConfirm = useCallback(() => {
    const figurePaths: Record<string, string[]> = {}
    for (const [key, figs] of Object.entries(figures)) {
      if (figs.length > 0) {
        figurePaths[key] = figs.map((f) => f.path || f.dataUrl)
      }
    }
    onConfirm(figurePaths, mergedProblems, absorbedKeys)
  }, [figures, mergedProblems, absorbedKeys, onConfirm])

  // 计算截图框位置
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
          {sourceName} · {mergedProblems.length} 道题 · 确认后整卷入库（非错题）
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
                <Chip
                  key={index}
                  active={currentPage === index}
                  onClick={() => setCurrentPage(index)}
                >
                  P{index + 1}
                </Chip>
              ))}
            </div>
            {isCropping ? (
              <Button size="sm" variant="secondary" onClick={cancelCropping}>
                取消截图
              </Button>
            ) : (
              <Button size="sm" onClick={startCropping}>
                ✂️ 截取配图
              </Button>
            )}
          </div>

          {/* 图片预览区 */}
          <div style={{ flex: 1, minHeight: 0, overflow: 'auto', padding: 'var(--space-3)', position: 'relative' }}>
            {isCropping && (
              <div
                style={{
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
                }}
              >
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
              
              {/* 截图选择框 */}
              {cropBox && cropBox.width > 5 && cropBox.height > 5 && (
                <div
                  style={{
                    position: 'absolute',
                    left: cropBox.left,
                    top: cropBox.top,
                    width: cropBox.width,
                    height: cropBox.height,
                    border: '2px dashed var(--accent)',
                    background: 'rgba(59, 130, 246, 0.2)',
                    pointerEvents: 'none',
                  }}
                />
              )}
            </div>
            
            {/* 隐藏的 canvas 用于裁剪 */}
            <canvas ref={canvasRef} style={{ display: 'none' }} />
          </div>

          {/* 待选区：截图暂存，同时接收从题目拖回的配图 */}
          <div
            onDragOver={(e) => {
              if (dragPayload) {
                e.preventDefault()
                e.dataTransfer.dropEffect = 'move'
              }
            }}
            onDragEnter={() => {
              if (dragPayload?.kind === 'figure') setIsDragOverStaging(true)
            }}
            onDragLeave={(e) => {
              if (e.currentTarget.contains(e.relatedTarget as Node)) return
              setIsDragOverStaging(false)
            }}
            onDrop={(e) => {
              e.preventDefault()
              handleDropToStaging()
            }}
            style={{
              flexShrink: 0,
              maxHeight: 180,
              overflow: 'auto',
              padding: 'var(--space-3)',
              borderTop: '1px solid var(--line)',
              background: isDragOverStaging ? 'var(--accent-soft, #eff6ff)' : 'var(--surface-2)',
              outline: isDragOverStaging ? '2px dashed var(--accent)' : 'none',
              outlineOffset: -4,
            }}
          >
            <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 'var(--space-2)' }}>
              待选区 · 已截取 {croppedImages.length} 张
              <span style={{ color: 'var(--fg-3)', fontWeight: 400 }}>
                （拖到右侧题目添加；题目配图也可拖回此处撤销）
              </span>
            </div>
            {croppedImages.length > 0 ? (
              <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
                {croppedImages.map((img) => (
                  <CroppedThumbnail
                    key={img.id}
                    dataUrl={img.dataUrl}
                    onDelete={() => deleteCroppedImage(img.id)}
                    onDragStart={(e) => handleDragStart(e, img.id)}
                    onDragEnd={handleDragEnd}
                  />
                ))}
              </div>
            ) : (
              <div style={{ fontSize: 12, color: 'var(--fg-3)' }}>
                暂无截图：框选左侧试卷图片即可截取配图
              </div>
            )}
          </div>
        </div>

        {/* 右侧：题目列表 */}
        <div style={{ display: 'flex', flexDirection: 'column', overflow: 'hidden', minHeight: 0 }}>
          <div style={{ padding: 'var(--space-2)', borderBottom: '1px solid var(--line)', display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap', alignItems: 'center' }}>
            <span style={{ fontSize: 12, color: 'var(--fg-3)', alignSelf: 'center' }}>
              共 {mergedProblems.length} 题 · 拖拽排序，按住 Shift 拖到另一题上可合并
            </span>
            {mergeNotice && (
              <span style={{ fontSize: 12, color: 'var(--green)' }}>
                {mergeNotice}
              </span>
            )}
            {mergeHistory.length > 0 && (
              <Button size="sm" variant="ghost" onClick={undoLastMerge} disabled={isImporting}>
                ↩ 撤销合并（{mergeHistory.length}）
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
                {sectionProblems.map((problem) => {
                  const key = problemKey(problem)
                  return (
                    <ProblemCard
                      key={key}
                      problem={problem}
                      figures={figures[key] || []}
                      onRemoveFigure={(i) => removeFigure(key, i)}
                      onDropCrop={() => handleDropCrop(key)}
                      onDropSlot={(position) => handleDropSlot(key, position)}
                      onMerge={() => handleMerge(key)}
                      isDragOverCrop={dragOverCropTarget === key}
                      dropSlotPosition={dropTarget?.key === key ? dropTarget.position : null}
                      onDragEnter={(e) => {
                        e.preventDefault()
                        if (dragPayload && dragPayload.kind !== 'figure') {
                          handleProblemDragOver(e, key)
                        }
                      }}
                      onDragLeave={(e) => {
                        // 只有离开整个卡片才清除
                        if (!e.currentTarget.contains(e.relatedTarget as Node)) {
                          setDropTarget(null)
                          setDragOverCropTarget(null)
                        }
                      }}
                      onDragOver={(e) => handleProblemDragOver(e, key)}
                      onCardDragStart={(e) => handleProblemDragStart(e, key)}
                      onCardDragEnd={handleDragEnd}
                      onFigureDragStart={(e, i) => handleFigureDragStart(e, key, i)}
                      onFigureDragEnd={handleDragEnd}
                      isDragging={draggingProblemKey === key}
                    />
                  )
                })}
              </div>
            ))}
          </div>

          {/* 底部统计 */}
          <div
            style={{
              padding: 'var(--space-3)',
              borderTop: '1px solid var(--line)',
              background: 'var(--surface-2)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 'var(--space-4)',
            }}
          >
            <div style={{ textAlign: 'center' }}>
              <div style={{ fontSize: 24, fontWeight: 700, color: 'var(--accent)' }}>
                {mergedProblems.length}
              </div>
              <div className="muted" style={{ fontSize: 12 }}>道题整卷入库</div>
            </div>
            <div style={{ display: 'flex', gap: 'var(--space-2)' }}>
              <Button
                onClick={handleConfirm}
                disabled={mergedProblems.length === 0 || isImporting}
              >
                {isImporting ? '入库中...' : '整卷入库'}
              </Button>
              <Button variant="ghost" onClick={onCancel} disabled={isImporting}>
                取消
              </Button>
            </div>
          </div>
        </div>
      </div>

      {/* 合并确认弹窗 */}
      <Sheet
        open={Boolean(pendingMerge && pendingMergePair)}
        title="确认合并题目"
        onClose={() => setPendingMerge(null)}
        footer={
          <div style={{ display: 'flex', gap: 'var(--space-2)', justifyContent: 'flex-end' }}>
            <Button variant="ghost" onClick={() => setPendingMerge(null)}>
              取消
            </Button>
            <Button onClick={confirmPendingMerge}>确认合并</Button>
          </div>
        }
      >
        {pendingMergePair && (
          <div style={{ fontSize: 14, lineHeight: 1.7 }}>
            <p style={{ marginTop: 0 }}>
              将把{problemLabel(pendingMergePair.later)}的题干追加到
              {problemLabel(pendingMergePair.earlier)}之后，合并为一题。
            </p>
            <ul style={{ paddingLeft: 20, color: 'var(--fg-2)' }}>
              <li>保留{problemLabel(pendingMergePair.earlier)}的题号、大题与页码</li>
              <li>
                {problemLabel(pendingMergePair.later)}的配图会一并挂到
                {problemLabel(pendingMergePair.earlier)}下
              </li>
              <li>合并后仍可通过「撤销合并」回退</li>
            </ul>
          </div>
        )}
      </Sheet>
    </div>
  )
}
