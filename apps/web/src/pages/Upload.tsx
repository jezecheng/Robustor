import { useEffect } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { openUploadDialog } from '../components/upload/uploadQueue'

/** Navigation compatibility only. Content confirmation/publication belongs to /review/:documentId. */
export default function Upload() {
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const documentId = params.get('document') || params.get('document_id')
  const taskId = params.get('ingest') || params.get('selective') || params.get('task')
  const operationId = params.get('operation')

  useEffect(() => {
    if (documentId) {
      navigate(`/review/${encodeURIComponent(documentId)}`, { replace: true })
    } else if (operationId) {
      navigate(`/jobs?operation=${encodeURIComponent(operationId)}`, { replace: true })
    } else if (taskId) {
      navigate(`/jobs?task=${encodeURIComponent(taskId)}`, { replace: true })
    } else {
      openUploadDialog()
      navigate('/jobs', { replace: true })
    }
  }, [documentId, taskId, operationId, navigate])

  return <div className="page" role="status">正在前往{documentId ? '校验台' : taskId || operationId ? '任务中心' : '上传对话框'}…</div>
}
