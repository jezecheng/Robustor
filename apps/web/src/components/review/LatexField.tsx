import { useState, useRef, useEffect } from 'react'
import type { ReactNode } from 'react'
import Latex from '../common/Latex'

/**
 * LaTeX 渲染 + 点击编辑的一体化字段。
 *
 * 交互：
 * - 默认态：LaTeX 渲染只读（可点击进入编辑）
 * - 点击 → 切为 textarea，自动 focus 并选中全部
 * - 失焦 / Esc / 点空白处 → 保存并切回渲染
 * - 已 Lock 字段：永远只读渲染，不可点击进入编辑
 *
 * 支持 multiline（多行 textarea）和单行（input）两种模式。
 */
export function LatexField({
  label,
  value,
  onChange,
  multiline = true,
  rows = 4,
  disabled = false,
  locked = false,
  placeholder,
}: {
  label: string
  value: string
  onChange: (v: string) => void
  multiline?: boolean
  rows?: number
  disabled?: boolean
  locked?: boolean
  placeholder?: string
}) {
  const [editing, setEditing] = useState(false)
  const [local, setLocal] = useState(value)
  const inputRef = useRef<HTMLTextAreaElement | HTMLInputElement>(null)
  const wrapperRef = useRef<HTMLDivElement>(null)

  // value 外部变化时同步本地
  useEffect(() => { setLocal(value) }, [value])

  // 进入编辑时 focus + 全选
  useEffect(() => {
    if (editing && inputRef.current) {
      inputRef.current.focus()
      inputRef.current.select()
    }
  }, [editing])

  const commit = () => {
    if (local !== value) onChange(local)
    setEditing(false)
  }

  const startEdit = () => {
    if (disabled || locked) return
    setLocal(value) // 重置为最新 prop
    setEditing(true)
  }

  const isLocked = locked
  const canEdit = !disabled && !isLocked

  if (editing) {
    return (
      <label className="wb-field wb-latex-field editing">
        <span>{label} <em className="wb-latex-hint">编辑中 · Esc 取消 · 失焦保存</em></span>
        {multiline ? (
          <textarea
            ref={inputRef as React.RefObject<HTMLTextAreaElement>}
            className="input wb-math-input"
            rows={rows}
            value={local}
            spellCheck={false}
            placeholder={placeholder}
            onChange={(e) => setLocal(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => { if (e.key === 'Escape') { setLocal(value); setEditing(false) } }}
          />
        ) : (
          <input
            ref={inputRef as React.RefObject<HTMLInputElement>}
            className="input wb-math-input"
            value={local}
            placeholder={placeholder}
            onChange={(e) => setLocal(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => { if (e.key === 'Escape') { setLocal(value); setEditing(false) } }}
          />
        )}
      </label>
    )
  }

  // 默认态：渲染 LaTeX，可点击进入编辑
  const clickable = canEdit
  return (
    <label className={`wb-field wb-latex-field${clickable ? ' clickable' : ''}${isLocked ? ' locked' : ''}`}>
      <span className="wb-latex-label">
        {label}
        {isLocked && <span className="wb-locked-badge" title="已 Lock，点击编辑无效">🔒 Locked</span>}
        {clickable && !isLocked && <span className="wb-latex-hint">（点击编辑）</span>}
      </span>
      <div
        ref={wrapperRef}
        className="wb-latex-display"
        onClick={clickable ? startEdit : undefined}
        role={clickable ? 'button' : undefined}
        tabIndex={clickable ? 0 : undefined}
        onKeyDown={(e) => { if (clickable && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); startEdit() } }}
        title={clickable ? '点击进入编辑' : isLocked ? '字段已 Lock' : undefined}
      >
        {value ? <Latex value={value} mixed block={multiline} textMode="latex" /> : <span className="wb-latex-empty">{placeholder ?? '（空 · 点击填写）'}</span>}
      </div>
    </label>
  )
}

/** 简单版渲染字段，纯显示不可编辑（用于只读展示） */
export function LatexOnly({ label, value }: { label: string; value: string }) {
  return <label className="wb-field wb-latex-field readonly">
    <span className="wb-latex-label">{label}</span>
    <div className="wb-latex-display wb-latex-readonly">
      {value ? <Latex value={value} mixed block textMode="latex" /> : <span className="wb-latex-empty">（空）</span>}
    </div>
  </label>
}
