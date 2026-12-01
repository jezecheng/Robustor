/**
 * 删除任务确认对话框
 */

import { Button } from '../ui/Button'
import { Sheet } from '../ui/Sheet'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiFetch } from '../api/client'

interface DeletePreview {
  job_id: string
  document_id: string | null
  document_name: string | null
  child_count: number
  problem_count: number
  total_problem_count: number
  related_job_count: number
}

interface DeleteJobDialogProps {
  jobId: string
  jobName: string
  jobType?: 'exam' | 'selective' | 'ingest'
  open: boolean
  onClose: () => void
  onDeleted?: () => void
}

export function DeleteJobDialog({
  jobId,
  jobName,
  jobType = 'exam',
  open,
  onClose,
  onDeleted,
}: DeleteJobDialogProps) {
  const queryClient = useQueryClient()

  // 获取删除预览
  const preview = useQuery({
    queryKey: ['delete-preview', jobId],
    queryFn: () => apiFetch<DeletePreview>(`/exam/jobs/${jobId}/delete-preview`),
    enabled: open,
  })

  // 删除 mutation
  const deleteMutation = useMutation({
    mutationFn: (cascade: boolean) =>
      apiFetch(
        `${jobType === 'ingest' ? '/exam/ingest/jobs' : '/exam/jobs'}/${jobId}?cascade=${cascade}`,
        { method: 'DELETE' },
      ),
    onSuccess: () => {
      // 刷新所有相关查询
      queryClient.invalidateQueries({ queryKey: ['selective-jobs'] })
      queryClient.invalidateQueries({ queryKey: ['exam-jobs'] })
      queryClient.invalidateQueries({ queryKey: ['ingest-jobs'] })
      queryClient.invalidateQueries({ queryKey: ['exam-queue-status'] })
      queryClient.invalidateQueries({ queryKey: ['documents'] })
      onDeleted?.()
      onClose()
    },
  })

  const handleDelete = (cascade: boolean) => {
    deleteMutation.mutate(cascade)
  }

  if (!open) return null

  const data = preview.data
  const hasRelatedData = data && (data.total_problem_count > 0 || data.child_count > 0 || data.related_job_count > 0)

  return (
    <Sheet open={open} onClose={onClose} title="删除任务">
      <div style={{ padding: 'var(--space-4)' }}>
        <p style={{ marginBottom: 'var(--space-3)' }}>
          确定删除任务「<strong>{jobName}</strong>」？
        </p>

        {preview.isLoading && (
          <p className="muted">正在检查关联数据...</p>
        )}

        {data && hasRelatedData && (
          <div
            style={{
              padding: 'var(--space-3)',
              background: 'var(--orange-soft)',
              borderRadius: 'var(--radius-md)',
              marginBottom: 'var(--space-3)',
            }}
          >
            <p style={{ fontWeight: 500, color: 'var(--orange)', marginBottom: 8 }}>
              ⚠️ 选择「全部删除」将同时删除：
            </p>
            <ul style={{ margin: 0, paddingLeft: 20, fontSize: 13 }}>
              {data.child_count > 0 && (
                <li>{data.child_count} 个子任务</li>
              )}
              {data.related_job_count > 0 && (
                <li>{data.related_job_count} 个关联任务</li>
              )}
              {data.total_problem_count > 0 && (
                <li>{data.total_problem_count} 道题目（含 {data.problem_count} 道错题）</li>
              )}
              {data.document_name && (
                <li>文档「{data.document_name}」及其媒体文件</li>
              )}
            </ul>
          </div>
        )}

        {deleteMutation.isError && (
          <p style={{ color: 'var(--red)', fontSize: 13, marginBottom: 'var(--space-3)' }}>
            删除失败: {String(deleteMutation.error)}
          </p>
        )}

        <div style={{ display: 'flex', gap: 'var(--space-2)', justifyContent: 'flex-end' }}>
          <Button variant="ghost" onClick={onClose} disabled={deleteMutation.isPending}>
            取消
          </Button>

          {hasRelatedData ? (
            <>
              <Button
                variant="secondary"
                onClick={() => handleDelete(false)}
                disabled={deleteMutation.isPending}
              >
                仅删除任务
              </Button>
              <Button
                variant="danger"
                onClick={() => handleDelete(true)}
                disabled={deleteMutation.isPending}
              >
                {deleteMutation.isPending ? '删除中...' : '全部删除'}
              </Button>
            </>
          ) : (
            <Button
              variant="danger"
              onClick={() => handleDelete(false)}
              disabled={deleteMutation.isPending}
            >
              {deleteMutation.isPending ? '删除中...' : '确认删除'}
            </Button>
          )}
        </div>
      </div>
    </Sheet>
  )
}
