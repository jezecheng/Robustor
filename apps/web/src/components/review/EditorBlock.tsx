import { useState } from 'react'
import type { ReactNode } from 'react'
import { Button } from '../../ui/Button'
import { FieldProvenance } from '../exam/FieldProvenance'
import type { FieldMetadata } from '../exam/locks'
import { lockedByPaths } from '../exam/locks'

export type EditorBlockProps = {
  title: string
  path: string
  meta?: FieldMetadata
  disabled?: boolean
  lockDisabled?: boolean
  onLock: (path: string, locked: boolean) => void
  onGenerate?: (path: string) => void
  preview?: ReactNode
  children: ReactNode
  description?: string
}

export function EditorBlock({ title, path, meta, disabled, lockDisabled, onLock, onGenerate, preview, children, description }: EditorBlockProps) {
  const [previewing, setPreviewing] = useState(false)
  const lockedPaths = lockedByPaths(meta, path)
  const exactLocked = Boolean(meta?.[path]?.locked)
  const inherited = lockedPaths.some((key) => key !== path)
  return <section className="wb-block" data-field-path={path}>
    <div className="wb-block-header">
      <h4>{title}</h4>
      <div className="wb-block-actions">
        {preview && <Button size="sm" variant="ghost" onClick={() => setPreviewing((value) => !value)} aria-pressed={previewing}>{previewing ? '编辑' : '预览'}</Button>}
        {onGenerate && <Button size="sm" variant="ghost" disabled={disabled || lockDisabled || lockedPaths.length > 0} onClick={() => onGenerate(path)}>AI 生成此块</Button>}
        <Button size="sm" variant="ghost" disabled={disabled || lockDisabled || inherited} onClick={() => onLock(path, !exactLocked)}
          aria-label={`${exactLocked ? '解除 Lock' : 'Lock'}：${title}`}
          title={inherited ? '由模块 Lock 保护；请在根模块显式解锁' : path.startsWith('parts/') ? '只保护这个小问；不保护其他小问' : '保护根字段与所有小问的对应模块'}>
          {inherited ? '随模块 Lock' : exactLocked ? '已 Lock · 解锁' : 'Lock'}
        </Button>
      </div>
    </div>
    <FieldProvenance meta={meta} path={path} />
    {description && <div className="wb-hint">{description}</div>}
    {lockedPaths.length > 0 && <div className="wb-lock-note">AI 不会覆盖此块；人工保存需明确确认，Lock 保持不变。</div>}
    {previewing ? <div className="wb-preview">{preview}</div> : <fieldset className="wb-fields" disabled={disabled}>{children}</fieldset>}
  </section>
}
