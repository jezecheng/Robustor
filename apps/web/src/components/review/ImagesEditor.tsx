import { useEffect, useState } from 'react'
import type { WorkflowProblemOut } from '../../api/queries/workflow'
import { Button } from '../../ui/Button'
import { ProtectedImage } from '../exam/ProtectedAsset'
import { resourcePath } from '../exam/model'
import { EditorBlock } from './EditorBlock'
import { TextField } from './Fields'

export function readImageData(file: File): Promise<string> {
  if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) return Promise.reject(new Error('请选择 PNG、JPEG 或 WebP 图片'))
  if (file.size > 10 * 1024 * 1024) return Promise.reject(new Error('单张图片不能超过 10 MB'))
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => typeof reader.result === 'string' ? resolve(reader.result) : reject(new Error('无法读取图片'))
    reader.onerror = () => reject(new Error('图片读取失败'))
    reader.readAsDataURL(file)
  })
}

export function ImagesEditor({ problem, onLock, onAdd, onDelete, disabled, unsavedFields, onDirtyChange }: {
  problem: WorkflowProblemOut; onLock: (path: string, locked: boolean) => void
  onAdd: (file: File, caption: string) => Promise<void>; onDelete: (imageId: string) => Promise<void>
  disabled?: boolean; unsavedFields?: boolean; onDirtyChange: (dirty: boolean) => void
}) {
  const [file, setFile] = useState<File | null>(null)
  const [caption, setCaption] = useState('')
  const [preview, setPreview] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [inputKey, setInputKey] = useState(0)
  useEffect(() => {
    onDirtyChange(Boolean(file || caption))
    return () => onDirtyChange(false)
  }, [file, caption, onDirtyChange])
  useEffect(() => {
    if (!file) { setPreview(null); return }
    const url = URL.createObjectURL(file)
    setPreview(url)
    return () => URL.revokeObjectURL(url)
  }, [file])
  const upload = async () => {
    if (!file) return
    setError('')
    try {
      await onAdd(file, caption)
      setFile(null); setCaption(''); setInputKey((value) => value + 1)
    } catch (failure) { setError(failure instanceof Error ? failure.message : '配图上传失败') }
  }
  return <EditorBlock title="题干配图" path="images" meta={problem.field_meta} onLock={onLock} disabled={disabled} lockDisabled={unsavedFields || Boolean(file)} description="这里仅保存题干证据。答案照片请使用独立的图片答案识别，不会成为题干配图。">
    {problem.images?.map((image) => <div key={image.id} className="wb-image-item">
      <ProtectedImage path={resourcePath(image.asset_id, image.image_url)} alt={image.caption || '题干附图'} caption={image.caption} />
      <Button type="button" size="sm" variant="ghost" disabled={disabled || unsavedFields} onClick={() => {
        if (window.confirm('从草稿移除这张题干配图？内容确认将失效。')) void onDelete(image.id).catch((failure) => setError(failure instanceof Error ? failure.message : '移除失败'))
      }}>移除配图</Button>
    </div>)}
    <label className="wb-field"><span>选择题干配图</span><input key={inputKey} type="file" accept="image/png,image/jpeg,image/webp" aria-label="选择题干配图" onChange={(event) => { setFile(event.target.files?.[0] ?? null); setError('') }} /></label>
    {preview && <img src={preview} className="wb-local-image" alt="待上传的题干配图" />}
    <TextField label="配图说明" value={caption} onChange={setCaption} />
    {unsavedFields && <div className="wb-hint">先保存题目输入，再上传或移除配图，以免提交旧版本。</div>}
    <div className="wb-action-row"><Button type="button" size="sm" onClick={() => void upload()} disabled={!file || disabled || unsavedFields}>上传题干配图</Button>
      {(file || caption) && <Button type="button" size="sm" variant="ghost" disabled={disabled} onClick={() => { setFile(null); setCaption(''); setInputKey((value) => value + 1) }}>放弃待上传配图</Button>}
    </div>
    {error && <div role="alert" className="exam-error">{error}</div>}
  </EditorBlock>
}
