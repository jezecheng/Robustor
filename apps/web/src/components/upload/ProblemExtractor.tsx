/**
 * 指定错题选择器 V2
 * 
 * 左侧：PDF 原图预览 + 截图工具
 * 右侧：题目列表（支持拖拽添加配图）
 */

import { useState, useRef, useCallback, useMemo, useEffect } from 'react'
import { Button } from '../../ui/Button'
import { Chip } from '../../ui/Chip'
import { Checkbox } from '../../ui/Checkbox'
import type { ExtractedProblem } from '../../api/queries/selective'
import 'katex/dist/katex.min.css'
import { InlineMath, BlockMath } from 'react-katex'

interface ProblemExtractorProps {
  pageImages: string[]
  problems: ExtractedProblem[]
  sourceName: string
  jobId: string
  onConfirm: (selectedNumbers: string[], figures: Record<string, string[]>) => void
  onCancel: () => void
  isImporting?: boolean
}

/** 渲染简单文本表格 */
function SimpleTable({ content }: { content: string }) {
  // 解析 |x|...|y|...| 格式的表格
  const rows = content.trim().split('\n').filter(line => line.includes('|'))
  if (rows.length === 0) return <span>{content}</span>
  
  const parseRow = (row: string) => {
    return row.split('|').filter(cell => cell.trim() !== '').map(cell => cell.trim())
  }
  
  const data = rows.map(parseRow)
  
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
                {cell === '…' || cell === '...' ? '…' : cell}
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
              {renderTextWithLatex(currentNonTable.join('\n'))}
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
          {renderTextWithLatex(currentNonTable.join('\n'))}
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

/** 渲染带 LaTeX 的文本 */
function renderTextWithLatex(text: string): JSX.Element[] {
  // 分割 LaTeX 和普通文本
  const parts = text.split(/(\$\$?[^$]+\$\$?)/g)
  
  return parts.map((part, i) => {
    if (part.startsWith('$$') && part.endsWith('$$')) {
      const latex = part.slice(2, -2)
      try {
        return <InlineMath key={i} math={latex} />
      } catch {
        return <code key={i}>{latex}</code>
      }
    } else if (part.startsWith('$') && part.endsWith('$')) {
      const latex = part.slice(1, -1)
      try {
        return <InlineMath key={i} math={latex} />
      } catch {
        return <code key={i}>{latex}</code>
      }
    } else {
      // 处理换行
      return (
        <span key={i}>
          {part.split('\n').map((line, j, arr) => (
            <span key={`${i}-${j}`}>
              {line}
              {j < arr.length - 1 && <br />}
            </span>
          ))}
        </span>
      )
    }
  })
}

/** 截图缩略图（可拖拽） */
function CroppedThumbnail({
  dataUrl,
  onDelete,
  onDragStart,
}: {
  dataUrl: string
  onDelete: () => void
  onDragStart: (e: React.DragEvent) => void
}) {
  return (
    <div
      draggable
      onDragStart={onDragStart}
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

/** 题目卡片（支持拖拽放置） */
function ProblemCard({
  problem,
  selected,
  onToggle,
  figures,
  onRemoveFigure,
  onDrop,
  isDragOver,
  onDragEnter,
  onDragLeave,
}: {
  problem: ExtractedProblem
  selected: boolean
  onToggle: () => void
  figures: Array<{ path: string; dataUrl: string }>
  onRemoveFigure: (index: number) => void
  onDrop: () => void
  isDragOver: boolean
  onDragEnter: () => void
  onDragLeave: () => void
}) {
  return (
    <div
      onDragOver={(e) => e.preventDefault()}
      onDragEnter={onDragEnter}
      onDragLeave={onDragLeave}
      onDrop={(e) => {
        e.preventDefault()
        onDrop()
      }}
      style={{
        padding: 'var(--space-3)',
        border: isDragOver
          ? '2px dashed var(--accent)'
          : selected
            ? '2px solid var(--red)'
            : '1px solid var(--line)',
        borderRadius: 'var(--radius-md)',
        background: isDragOver
          ? 'var(--accent-soft)'
          : selected
            ? 'var(--red-soft)'
            : 'var(--surface)',
        marginBottom: 'var(--space-2)',
        cursor: 'pointer',
        transition: 'all 0.15s',
      }}
      onClick={onToggle}
    >
      <div style={{ display: 'flex', gap: 'var(--space-2)', alignItems: 'flex-start' }}>
        <Checkbox checked={selected} onChange={onToggle} />
        <div style={{ flex: 1, minWidth: 0 }}>
          {/* 题目头部 */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 4 }}>
            <span style={{ fontWeight: 600 }}>{problem.number}.</span>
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
            <StemRenderer content={problem.stem} />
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
                  style={{
                    position: 'relative',
                    maxWidth: 120,
                    border: '1px solid var(--line)',
                    borderRadius: 'var(--radius-sm)',
                    overflow: 'hidden',
                    background: 'white',
                  }}
                >
                  <img
                    src={fig.dataUrl}
                    alt={`配图${i + 1}`}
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
  const [selected, setSelected] = useState<Set<string>>(new Set())
  
  // 配图管理：题号 -> [{path, dataUrl}]
  const [figures, setFigures] = useState<Record<string, Array<{ path: string; dataUrl: string }>>>({})
  
  // 截图模式
  const [isCropping, setIsCropping] = useState(false)
  const [cropStart, setCropStart] = useState<{ x: number; y: number } | null>(null)
  const [cropEnd, setCropEnd] = useState<{ x: number; y: number } | null>(null)
  
  // 已截取的图片列表
  const [croppedImages, setCroppedImages] = useState<Array<{ id: string; dataUrl: string }>>([])
  
  // 拖拽状态
  const [dragOverProblem, setDragOverProblem] = useState<string | null>(null)
  const [draggingImageId, setDraggingImageId] = useState<string | null>(null)
  
  const imageRef = useRef<HTMLImageElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)

  // 按大题分组
  const groupedProblems = useMemo(() => {
    const groups: Record<string, ExtractedProblem[]> = {}
    for (const p of problems) {
      const section = p.section || '其他'
      if (!groups[section]) groups[section] = []
      groups[section].push(p)
    }
    return groups
  }, [problems])

  const toggleSelect = useCallback((number: string) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(number)) {
        next.delete(number)
      } else {
        next.add(number)
      }
      return next
    })
  }, [])

  const selectAll = useCallback(() => {
    setSelected(new Set(problems.map((p) => p.number)))
  }, [problems])

  const clearSelection = useCallback(() => {
    setSelected(new Set())
  }, [])

  const selectSection = useCallback((section: string) => {
    const sectionProblems = problems.filter((p) => (p.section || '其他') === section)
    setSelected((prev) => {
      const next = new Set(prev)
      for (const p of sectionProblems) {
        next.add(p.number)
      }
      return next
    })
  }, [problems])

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

  // 拖拽开始
  const handleDragStart = useCallback((e: React.DragEvent, imageId: string) => {
    setDraggingImageId(imageId)
    e.dataTransfer.setData('text/plain', imageId)
    e.dataTransfer.effectAllowed = 'move'
  }, [])

  // 放置到题目
  const handleDropToProblem = useCallback((problemNumber: string) => {
    if (!draggingImageId) return
    
    const image = croppedImages.find((img) => img.id === draggingImageId)
    if (!image) return
    
    // 添加到题目
    setFigures((prev) => ({
      ...prev,
      [problemNumber]: [
        ...(prev[problemNumber] || []),
        { path: '', dataUrl: image.dataUrl },
      ],
    }))
    
    // 从截图列表移除
    setCroppedImages((prev) => prev.filter((img) => img.id !== draggingImageId))
    setDraggingImageId(null)
    setDragOverProblem(null)
  }, [draggingImageId, croppedImages])

  // 删除题目配图
  const removeFigure = useCallback((problemNumber: string, index: number) => {
    setFigures((prev) => {
      const current = prev[problemNumber] || []
      return {
        ...prev,
        [problemNumber]: current.filter((_, i) => i !== index),
      }
    })
  }, [])

  const handleConfirm = useCallback(() => {
    const figurePaths: Record<string, string[]> = {}
    for (const [num, figs] of Object.entries(figures)) {
      if (figs.length > 0) {
        figurePaths[num] = figs.map((f) => f.path || f.dataUrl)
      }
    }
    onConfirm(Array.from(selected), figurePaths)
  }, [selected, figures, onConfirm])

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
        <div style={{ fontSize: 18, fontWeight: 600 }}>📝 标记错题</div>
        <div className="muted" style={{ fontSize: 13 }}>
          {sourceName} · {problems.length} 道题
        </div>
      </div>

      {/* 主体内容 */}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', flex: 1, overflow: 'hidden' }}>
        {/* 左侧：PDF 预览 + 截图 */}
        <div style={{ borderRight: '1px solid var(--line)', display: 'flex', flexDirection: 'column' }}>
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
          <div style={{ flex: 1, overflow: 'auto', padding: 'var(--space-3)', position: 'relative' }}>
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

          {/* 已截取的图片列表 */}
          {croppedImages.length > 0 && (
            <div
              style={{
                padding: 'var(--space-3)',
                borderTop: '1px solid var(--line)',
                background: 'var(--surface-2)',
              }}
            >
              <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 'var(--space-2)' }}>
                已截取 {croppedImages.length} 张图片（拖到右侧题目添加）
              </div>
              <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
                {croppedImages.map((img) => (
                  <CroppedThumbnail
                    key={img.id}
                    dataUrl={img.dataUrl}
                    onDelete={() => deleteCroppedImage(img.id)}
                    onDragStart={(e) => handleDragStart(e, img.id)}
                  />
                ))}
              </div>
            </div>
          )}
        </div>

        {/* 右侧：题目列表 */}
        <div style={{ display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
          {/* 操作栏 */}
          <div style={{ padding: 'var(--space-2)', borderBottom: '1px solid var(--line)', display: 'flex', gap: 'var(--space-2)' }}>
            <Button size="sm" variant="ghost" onClick={selectAll}>全选</Button>
            <Button size="sm" variant="ghost" onClick={clearSelection}>清空</Button>
            <div style={{ flex: 1 }} />
            <span style={{ fontSize: 12, color: 'var(--fg-3)', alignSelf: 'center' }}>
              已选 {selected.size} 题
            </span>
          </div>

          {/* 题目列表 */}
          <div style={{ flex: 1, overflow: 'auto', padding: 'var(--space-3)' }}>
            {Object.entries(groupedProblems).map(([section, sectionProblems]) => (
              <div key={section} style={{ marginBottom: 'var(--space-4)' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--space-2)' }}>
                  <div style={{ fontSize: 14, fontWeight: 600, color: 'var(--fg-2)' }}>{section}</div>
                  <button
                    onClick={() => selectSection(section)}
                    style={{
                      fontSize: 11,
                      color: 'var(--accent)',
                      background: 'none',
                      border: 'none',
                      cursor: 'pointer',
                    }}
                  >
                    选此类
                  </button>
                </div>
                {sectionProblems.map((problem) => (
                  <ProblemCard
                    key={problem.number}
                    problem={problem}
                    selected={selected.has(problem.number)}
                    onToggle={() => toggleSelect(problem.number)}
                    figures={figures[problem.number] || []}
                    onRemoveFigure={(i) => removeFigure(problem.number, i)}
                    onDrop={() => handleDropToProblem(problem.number)}
                    isDragOver={dragOverProblem === problem.number}
                    onDragEnter={() => setDragOverProblem(problem.number)}
                    onDragLeave={() => setDragOverProblem(null)}
                  />
                ))}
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
              <div style={{ fontSize: 24, fontWeight: 700, color: selected.size > 0 ? 'var(--red)' : 'var(--fg-3)' }}>
                {selected.size}
              </div>
              <div className="muted" style={{ fontSize: 12 }}>道错题</div>
            </div>
            <div style={{ display: 'flex', gap: 'var(--space-2)' }}>
              <Button
                onClick={handleConfirm}
                disabled={selected.size === 0 || isImporting}
              >
                {isImporting ? '导入中...' : '导入错题'}
              </Button>
              <Button variant="ghost" onClick={onCancel} disabled={isImporting}>
                取消
              </Button>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
