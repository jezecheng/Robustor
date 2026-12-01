import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useIngestJobs } from '../api/queries/ingest'
import { Button } from '../ui/Button'
import { Icon } from '../ui/Icon'
import { DeleteJobDialog } from '../components/DeleteJobDialog'

const STATUS_LABEL: Record<string, string> = {
  queued: '等待中',
  running: '抽取中',
  review: '待校对',
  done: '已入库',
  failed: '失败',
  analyzing: 'AI 解题中',
}

export default function Review() {
  const navigate = useNavigate()
  const jobsQuery = useIngestJobs(50)
  const [deleteJob, setDeleteJob] = useState<{ id: string; name: string } | null>(null)

  // review 状态：等用户进入校对台
  const reviewJobs = (jobsQuery.data ?? [])
    .filter((j) => j.status === 'review')
    .sort((a, b) => (a.created_at < b.created_at ? 1 : -1))

  // failed 状态：最近 7 天内失败的上传也展示出来（灰色，带原因）
  const failedJobs = (jobsQuery.data ?? [])
    .filter((j) => j.status === 'failed')
    .filter((j) => {
      const dt = new Date(j.created_at).getTime()
      return Date.now() - dt < 7 * 24 * 3600 * 1000
    })
    .sort((a, b) => (a.created_at < b.created_at ? 1 : -1))

  return (
    <div style={{ padding: '20px 24px', maxWidth: 960 }}>
      <div style={{ marginBottom: 20 }}>
        <h2 style={{ margin: 0, fontSize: 20, fontWeight: 600 }}>
          校对台
          {reviewJobs.length > 0 && (
            <span
              style={{
                marginLeft: 10,
                fontSize: 13,
                fontWeight: 500,
                color: 'var(--ink-3)',
              }}
            >
              待校对 {reviewJobs.length} 份
            </span>
          )}
        </h2>
        <p style={{ margin: '6px 0 0', fontSize: 13, color: 'var(--ink-3)' }}>
          AI 已自动抽取题干和选项，请逐份核对；确认无误后才会进入题库。
        </p>
      </div>

      {jobsQuery.isLoading && (
        <div style={{ padding: 24, color: 'var(--ink-3)' }}>加载中...</div>
      )}

      {!jobsQuery.isLoading && reviewJobs.length === 0 && (
        <div
          style={{
            padding: '48px 24px',
            textAlign: 'center',
            color: 'var(--ink-3)',
            background: 'var(--surface-2)',
            borderRadius: 'var(--radius-md)',
          }}
        >
          <Icon name="ClipboardCheck" size={32} style={{ marginBottom: 12, opacity: 0.5 }} />
          <div style={{ fontSize: 15, fontWeight: 500, color: 'var(--ink-2)', marginBottom: 4 }}>
            暂无待校对试卷
          </div>
          <div style={{ fontSize: 13, marginBottom: 16 }}>
            上传 PDF 后，AI 会自动抽题；抽完后试卷会出现在这里。
          </div>
          <Button variant="primary" onClick={() => navigate('/upload')}>
            <Icon name="Upload" size={14} style={{ marginRight: 6 }} />
            上传新资料
          </Button>
        </div>
      )}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        {reviewJobs.map((job) => (
          <div
            key={job.id}
            style={{
              padding: '16px 18px',
              background: 'var(--surface-1)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-md)',
              display: 'flex',
              alignItems: 'center',
              gap: 16,
              transition: 'border-color 120ms',
            }}
            onMouseEnter={(e) => {
              ;(e.currentTarget as HTMLDivElement).style.borderColor = 'var(--accent)'
            }}
            onMouseLeave={(e) => {
              ;(e.currentTarget as HTMLDivElement).style.borderColor = 'var(--border)'
            }}
          >
            <div
              style={{
                width: 40,
                height: 40,
                borderRadius: 'var(--radius-sm)',
                background: 'var(--accent-soft)',
                color: 'var(--accent-ink)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                flexShrink: 0,
              }}
            >
              <Icon name="FileText" size={20} />
            </div>

            <div style={{ flex: 1, minWidth: 0 }}>
              <div
                style={{
                  fontSize: 14,
                  fontWeight: 600,
                  color: 'var(--ink)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {job.source_name}
              </div>
              <div
                style={{
                  fontSize: 12,
                  color: 'var(--ink-3)',
                  marginTop: 4,
                  display: 'flex',
                  gap: 14,
                  alignItems: 'center',
                }}
              >
                <span
                  style={{
                    color: 'var(--accent)',
                    background: 'var(--accent-soft)',
                    padding: '2px 8px',
                    borderRadius: 10,
                    fontWeight: 500,
                  }}
                >
                  {STATUS_LABEL[job.status] ?? job.status}
                </span>
                <span>创建于 {new Date(job.created_at).toLocaleString()}</span>
              </div>
            </div>

            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setDeleteJob({ id: job.id, name: job.source_name })}
                style={{ color: '#c0392b' }}
                className="tip tip-left"
                data-tip="删除整张试卷及其题目数据"
              >
                删除
              </Button>
              <Button
                variant="primary"
                onClick={() => navigate(`/upload?ingest=${job.id}`)}
              >
                <Icon name="ClipboardCheck" size={14} style={{ marginRight: 6 }} />
                进入校对
              </Button>
            </div>
          </div>
        ))}
      </div>

      {/* ===== 失败任务区 ===== */}
      {failedJobs.length > 0 && (
        <div style={{ marginTop: 32 }}>
          <div
            style={{
              fontSize: 14,
              fontWeight: 600,
              color: 'var(--ink-3)',
              marginBottom: 10,
              display: 'flex',
              alignItems: 'center',
              gap: 8,
            }}
          >
            <Icon name="Info" size={14} />
            最近失败的上传
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {failedJobs.map((job) => (
              <div
                key={job.id}
                style={{
                  padding: '12px 16px',
                  background: 'var(--surface-2)',
                  border: '1px solid var(--border)',
                  borderRadius: 'var(--radius-md)',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 14,
                  opacity: 0.85,
                }}
              >
                <div
                  style={{
                    width: 36,
                    height: 36,
                    borderRadius: 'var(--radius-sm)',
                    background: 'rgba(231, 76, 60, 0.1)',
                    color: '#e74c3c',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    flexShrink: 0,
                  }}
                >
                  <Icon name="TriangleExclamationPoint" size={18} />
                </div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div
                    style={{
                      fontSize: 13,
                      fontWeight: 600,
                      color: 'var(--ink)',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    {job.source_name}
                  </div>
                  <div
                    style={{
                      fontSize: 12,
                      color: '#c0392b',
                      marginTop: 3,
                      lineHeight: 1.4,
                    }}
                  >
                    {job.error || '任务失败'}
                  </div>
                </div>
                <Button variant="ghost" size="sm" onClick={() => navigate('/upload')}>
                  <Icon name="Upload" size={12} style={{ marginRight: 4 }} />
                  重新上传
                </Button>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 删除确认对话框（复用 Jobs 页的 DeleteJobDialog） */}
      <DeleteJobDialog
        jobId={deleteJob?.id ?? ''}
        jobName={deleteJob?.name ?? ''}
        jobType="ingest"
        open={!!deleteJob}
        onClose={() => setDeleteJob(null)}
      />
    </div>
  )
}
