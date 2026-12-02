import { useEffect, useState } from 'react'
import type { CSSProperties } from 'react'
import { createProtectedObjectUrl } from '../../api/client'
import type { ProtectedObjectUrl } from '../../api/client'
import { Button } from '../../ui/Button'
import './exam.css'

export function useProtectedAsset(path: string | null | undefined, enabled = true) {
  const [state, setState] = useState<{ url: string | null; error: string | null; loading: boolean }>({ url: null, error: null, loading: false })
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    let disposed = false
    let resource: ProtectedObjectUrl | undefined
    setState({ url: null, error: null, loading: Boolean(path && enabled) })
    if (path && enabled) {
      void createProtectedObjectUrl(path, { signal: controller.signal, notifyOnError: false }).then((result) => {
        if (disposed) { result.revoke(); return }
        resource = result
        setState({ url: result.url, error: null, loading: false })
      }).catch((error: unknown) => {
        if (!disposed && !controller.signal.aborted) setState({ url: null, error: error instanceof Error ? error.message : '资源读取失败', loading: false })
      })
    }
    return () => {
      disposed = true
      controller.abort()
      resource?.revoke()
    }
  }, [path, enabled, attempt])
  return { ...state, retry: () => setAttempt((value) => value + 1) }
}

export type ProtectedImageProps = {
  path: string | null | undefined
  alt: string
  className?: string
  style?: CSSProperties
  caption?: string
}

export function ProtectedImage({ path, alt, className, style, caption }: ProtectedImageProps) {
  const asset = useProtectedAsset(path)
  return <figure className={`exam-image ${className ?? ''}`}>
    {asset.loading && <div className="muted" role="status">正在读取受保护图片…</div>}
    {asset.error && <div role="alert" className="exam-error">{asset.error} <Button size="sm" onClick={asset.retry}>重试</Button></div>}
    {!path && <div className="muted">图片暂不可用</div>}
    {asset.url && <a href={asset.url} target="_blank" rel="noreferrer" aria-label={`放大查看${alt}`}><img src={asset.url} alt={alt} style={style} /></a>}
    {caption && <figcaption className="muted">{caption}</figcaption>}
  </figure>
}

export function ProtectedPdf({ path, title }: { path: string | null; title: string }) {
  const asset = useProtectedAsset(path)
  if (asset.error) return <div role="alert" className="exam-error">{asset.error} <Button size="sm" onClick={asset.retry}>重试</Button></div>
  if (asset.loading) return <div role="status" className="muted">正在读取受保护原卷…</div>
  if (!asset.url) return <div className="muted">未保留原 PDF；可以核对原始页面。</div>
  return <iframe src={asset.url} title={title} className="exam-pdf" />
}
