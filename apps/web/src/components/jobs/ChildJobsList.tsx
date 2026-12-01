/**
 * 子任务列表组件
 * 
 * 展示 analyze 母任务的子任务状态
 */

import type { JobChild } from '../../api/queries/selective'

function StatusIcon({ status }: { status: string }) {
  switch (status) {
    case 'done':
      return <span style={{ color: 'var(--green)' }}>✓</span>
    case 'running':
      return <span style={{ color: 'var(--accent)' }}>⏳</span>
    case 'failed':
      return <span style={{ color: 'var(--red)' }}>✗</span>
    default:
      return <span style={{ color: 'var(--fg-3)' }}>○</span>
  }
}

function formatTokens(n: number): string {
  if (n >= 1000) return (n / 1000).toFixed(1) + 'k'
  return n.toString()
}

export interface ChildJobsListProps {
  isLoading: boolean
  children: JobChild[]
}

export function ChildJobsList({ isLoading, children }: ChildJobsListProps) {
  return (
    <div
      style={{
        marginTop: 'var(--space-2)',
        paddingLeft: 'var(--space-3)',
        borderLeft: '2px solid var(--line)',
      }}
    >
      {isLoading && (
        <div className="muted" style={{ fontSize: 12, padding: 'var(--space-2)' }}>
          加载子任务...
        </div>
      )}
      
      {children.map((child, index) => {
        const isLast = index === children.length - 1
        const childTokens = (child.token_input || 0) + (child.token_output || 0)
        
        return (
          <div
            key={child.id}
            style={{
              padding: 'var(--space-2) 0',
              borderBottom: isLast ? 'none' : '1px solid var(--line-soft)',
              display: 'flex',
              alignItems: 'center',
              gap: 'var(--space-2)',
              fontSize: 12,
            }}
          >
            <span style={{ color: 'var(--fg-3)' }}>
              {isLast ? '└─' : '├─'}
            </span>
            <StatusIcon status={child.status} />
            <span 
              style={{ 
                flex: 1, 
                overflow: 'hidden', 
                textOverflow: 'ellipsis', 
                whiteSpace: 'nowrap' 
              }}
            >
              {child.problem_stem || `题目 ${index + 1}`}
            </span>
            {childTokens > 0 && (
              <span style={{ color: 'var(--fg-3)', fontSize: 11 }}>
                {formatTokens(childTokens)}
              </span>
            )}
            {child.error && (
              <span style={{ color: 'var(--red)', fontSize: 11 }} title={child.error}>
                ✗
              </span>
            )}
          </div>
        )
      })}
      
      {children.length === 0 && !isLoading && (
        <div className="muted" style={{ fontSize: 12, padding: 'var(--space-2)' }}>
          无子任务
        </div>
      )}
    </div>
  )
}
