import { useNavigate } from 'react-router-dom'
import { useIngestJobs } from '../api/queries/ingest'
import { Button } from '../ui/Button'
import { Icon } from '../ui/Icon'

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

  // 只保留"待校对"状态的任务；按 created_at 倒序
  const reviewJobs = (jobsQuery.data ?? [])
    .filter((j) => j.status === 'review')
    .sort((a, b) => (a.created_at < b.created_at ? 1 : -1))

  return (
    <div style={{ padding: '20px 24px', maxWidth: 960 }}>
      <div style={{ marginBottom: 20 }}>
        <h2 style={{ margin: 0, fontSize: 20, fontWeight: 600 }}>
          待校对
          {reviewJobs.length > 0 && (
            <span
              style={{
                marginLeft: 10,
                fontSize: 13,
                fontWeight: 500,
                color: 'var(--ink-3)',
              }}
            >
              共 {reviewJobs.length} 份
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

            <Button
              variant="primary"
              onClick={() => navigate(`/upload?ingest=${job.id}`)}
            >
              <Icon name="ClipboardCheck" size={14} style={{ marginRight: 6 }} />
              进入校对
            </Button>
          </div>
        ))}
      </div>
    </div>
  )
}
