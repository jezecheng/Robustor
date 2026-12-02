import { useEffect, useRef, useState } from 'react'
import type { WorkflowDocumentOut } from '../../api/queries/workflow'
import { downloadApiFile } from '../../api/client'
import { Button } from '../../ui/Button'
import { ProtectedImage, ProtectedPdf } from './ProtectedAsset'
import { resourcePath } from './model'
import './exam.css'

export type OriginalDocumentViewerProps = {
  document: WorkflowDocumentOut
  pageNumber?: number | null
}

export function OriginalDocumentViewer({ document, pageNumber }: OriginalDocumentViewerProps) {
  const pages = document.pages ?? []
  const [pageId, setPageId] = useState(pages[0]?.id ?? '')
  const [cleaned, setCleaned] = useState(false)
  const [pdf, setPdf] = useState(false)
  const [downloadError, setDownloadError] = useState('')
  const [downloading, setDownloading] = useState(false)
  const focus = useRef('')
  useEffect(() => {
    const token = `${document.id}:${pageNumber ?? ''}`
    if (pageNumber != null && focus.current !== token) {
      const target = pages.find((page) => page.idx + 1 === pageNumber)
      if (target) { focus.current = token; setPageId(target.id); setCleaned(false); setPdf(false); return }
    }
    if (pageNumber == null) focus.current = token
    if (!pages.some((page) => page.id === pageId)) setPageId(pages[0]?.id ?? '')
  }, [document.id, pageNumber, pages, pageId])
  const page = pages.find((item) => item.id === pageId)
  const original = resourcePath(document.original_file_asset_id, document.original_file_url)
  const cleanedPath = resourcePath(page?.cleaned_image_asset_id, page?.cleaned_image_url)
  const image = cleaned && cleanedPath ? cleanedPath : resourcePath(page?.image_asset_id, page?.image_url)
  const download = async () => {
    if (!original) return
    setDownloading(true); setDownloadError('')
    try { await downloadApiFile(original, /\.pdf$/i.test(document.source_name) ? document.source_name : `${document.source_name}.pdf`, { notifyOnError: false }) }
    catch (error) { setDownloadError(error instanceof Error ? error.message : '下载失败') }
    finally { setDownloading(false) }
  }
  return <section className="exam-original" aria-label="原卷预览">
    <div className="exam-original-controls">
      <h3>原卷预览</h3>
      <Button size="sm" onClick={() => setPdf(false)} aria-pressed={!pdf}>原始页面</Button>
      {original && <Button size="sm" onClick={() => setPdf(true)} aria-pressed={pdf}>原 PDF</Button>}
      {original && <Button size="sm" variant="ghost" disabled={downloading} onClick={() => void download()}>{downloading ? '下载中…' : '下载原卷'}</Button>}
    </div>
    {downloadError && <div role="alert" className="exam-error">{downloadError}</div>}
    {pdf ? <ProtectedPdf path={original} title={`原始 PDF：${document.source_name}`} /> : <>
      <div className="exam-original-controls">
        <label>页码 <select className="input" aria-label="原卷页码" value={pageId} onChange={(event) => { setPageId(event.target.value); setCleaned(false) }}>
          {pages.map((item) => <option key={item.id} value={item.id}>第 {item.idx + 1} 页</option>)}
        </select></label>
        {cleanedPath && <label className="exam-checkbox"><input type="checkbox" checked={cleaned} onChange={(event) => setCleaned(event.target.checked)} />查看清理页（默认保留原图）</label>}
      </div>
      {page ? <ProtectedImage path={image} alt={`${cleaned ? '清理' : '原始'}试卷第 ${page.idx + 1} 页`} /> : <div className="muted">暂无原始页面；请检查源提取任务。</div>}
    </>}
  </section>
}
