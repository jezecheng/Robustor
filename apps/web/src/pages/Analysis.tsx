import { useMemo } from 'react'
import { Link } from 'react-router-dom'
import { Card } from '../ui/Card'
import { Icon } from '../ui/Icon'
import { useStats } from '../api/queries/stats'
import { useTags } from '../api/queries/problems'
import type { StatItem } from '../api/queries/stats'

const SUBJECT_LABEL: Record<string, string> = {
  math: '数学',
  physics: '物理',
  chemistry: '化学',
}

function Bar({
  name,
  count,
  max,
  color,
}: {
  name: string
  count: number
  max: number
  color: string
}) {
  const percent = max > 0 ? Math.max(4, Math.round((count / max) * 100)) : 0
  return (
    <div className="row" style={{ gap: 10 }}>
      <span
        style={{
          width: 100,
          flexShrink: 0,
          fontSize: 13,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
        }}
        title={name}
      >
        {name}
      </span>
      <span
        style={{
          position: 'relative',
          flex: 1,
          height: 10,
          borderRadius: 999,
          background: 'var(--surface-3)',
          overflow: 'hidden',
        }}
      >
        <span
          style={{
            position: 'absolute',
            inset: '0 auto 0 0',
            width: `${percent}%`,
            borderRadius: 999,
            background: color,
          }}
        />
      </span>
      <span className="mono muted" style={{ width: 32, textAlign: 'right', fontSize: 12 }}>
        {count}
      </span>
    </div>
  )
}

function maxCount(items: StatItem[]): number {
  return items.reduce((acc, item) => Math.max(acc, item.count), 0)
}

/** 计算掌握程度分布（基于题数，简化实现） */
function computeMasteryDistribution(knowledge: StatItem[]) {
  // 由于后端暂不支持错误率，用题目数量近似：
  // - 题目少 (<=2) 视为"已掌握"（错得少）
  // - 题目中等 (3-5) 视为"需巩固"
  // - 题目多 (>5) 视为"薄弱点"（错得多）
  let mastered = 0
  let needPractice = 0
  let weak = 0

  for (const item of knowledge) {
    if (item.count <= 2) mastered++
    else if (item.count <= 5) needPractice++
    else weak++
  }

  return { mastered, needPractice, weak, total: knowledge.length }
}

interface WeakPointItemProps {
  rank: number
  name: string
  count: number
  tagId?: string
}

function WeakPointItem({ rank, name, count, tagId }: WeakPointItemProps) {
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 8,
        padding: '12px 0',
        borderBottom: '1px solid var(--line)',
      }}
    >
      <div className="row" style={{ gap: 12 }}>
        <span
          style={{
            width: 24,
            height: 24,
            borderRadius: '50%',
            background: rank <= 3 ? 'var(--danger)' : 'var(--surface-3)',
            color: rank <= 3 ? '#fff' : 'var(--ink-2)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            fontSize: 12,
            fontWeight: 600,
            flexShrink: 0,
          }}
        >
          {rank}
        </span>
        <span
          style={{
            flex: 1,
            fontWeight: 500,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
          title={name}
        >
          {name}
        </span>
        <span
          className="mono"
          style={{
            fontSize: 13,
            color: 'var(--danger)',
            flexShrink: 0,
          }}
        >
          {count} 题
        </span>
      </div>
      <div className="row" style={{ gap: 8, marginLeft: 36 }}>
        {tagId ? (
          <>
            <Link
              to={`/problems?knowledgeTagId=${tagId}`}
              className="btn btn-secondary btn-sm"
              style={{ fontSize: 12, padding: '4px 8px' }}
            >
              <Icon name="Eye" size={12} style={{ marginRight: 4 }} />
              查看错题
            </Link>
            <Link
              to={`/export?tagId=${tagId}`}
              className="btn btn-secondary btn-sm"
              style={{ fontSize: 12, padding: '4px 8px' }}
            >
              <Icon name="Download" size={12} style={{ marginRight: 4 }} />
              导出
            </Link>
          </>
        ) : (
          <span className="muted" style={{ fontSize: 12 }}>
            无法定位标签
          </span>
        )}
      </div>
    </div>
  )
}

function DistributionBar({
  label,
  count,
  total,
  color,
}: {
  label: string
  count: number
  total: number
  color: string
}) {
  const percent = total > 0 ? Math.round((count / total) * 100) : 0
  return (
    <div className="row" style={{ gap: 12 }}>
      <span style={{ width: 140, fontSize: 13, flexShrink: 0 }}>{label}</span>
      <span
        style={{
          position: 'relative',
          flex: 1,
          height: 18,
          borderRadius: 999,
          background: 'var(--surface-3)',
          overflow: 'hidden',
        }}
      >
        <span
          style={{
            position: 'absolute',
            inset: '0 auto 0 0',
            width: `${Math.max(2, percent)}%`,
            borderRadius: 999,
            background: color,
          }}
        />
      </span>
      <span className="mono" style={{ width: 60, textAlign: 'right', fontSize: 12 }}>
        {count} 个
      </span>
    </div>
  )
}

export default function Analysis() {
  const stats = useStats()
  const tags = useTags({ type: 'knowledge', status: 'approved' })
  const data = stats.data

  // 建立 name -> tagId 的映射
  const tagNameToId = useMemo(() => {
    const map = new Map<string, string>()
    for (const tag of tags.data ?? []) {
      map.set(tag.name, tag.id)
    }
    return map
  }, [tags.data])

  if (stats.isLoading) {
    return (
      <div className="page">
        <div className="empty">
          <div className="empty-title">加载中…</div>
          <div>正在分析学情数据。</div>
        </div>
      </div>
    )
  }

  if (stats.isError || !data) {
    return (
      <div className="page">
        <div className="empty">
          <div className="empty-title">数据加载失败</div>
          <div>{stats.error?.message ?? '请确认后端 8000 已启动。'}</div>
        </div>
      </div>
    )
  }

  const knowledge = data.by_knowledge ?? []
  const subjects = data.by_subject ?? []
  const weakPoints = knowledge.slice(0, 10) // 按数量降序，取 Top10 作为薄弱点
  const mastery = computeMasteryDistribution(knowledge)

  if (!data.total) {
    return (
      <div className="page">
        <div className="page-head">
          <div>
            <h1 className="page-title">
              <Icon name="ChartBar" size={22} style={{ marginRight: 8, verticalAlign: -3 }} />
              学情分析
            </h1>
            <p className="page-desc">分析知识薄弱点，制定针对性复习计划</p>
          </div>
        </div>
        <div className="empty">
          <div className="empty-title">还没有数据</div>
          <div>入库题目 ≥1 后，这里展示学情分析报告。</div>
          <div className="row-wrap" style={{ justifyContent: 'center', gap: 8, marginTop: 12 }}>
            <Link to="/upload" className="btn btn-primary btn-sm">
              去上传作业
            </Link>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1 className="page-title">
            <Icon name="ChartBar" size={22} style={{ marginRight: 8, verticalAlign: -3 }} />
            学情分析
          </h1>
          <p className="page-desc">
            共 {data.total} 题 · {knowledge.length} 个知识点 · {weakPoints.length} 个薄弱点
          </p>
        </div>
        <div className="page-actions">
          <Link to="/export" className="btn btn-primary">
            <Icon name="Download" size={16} style={{ marginRight: 6 }} />
            导出报告
          </Link>
        </div>
      </div>

      {/* 第一行：总览 + 学科分布 */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'minmax(0, 280px) minmax(0, 1fr)',
          gap: 'var(--space-4)',
          alignItems: 'stretch',
        }}
      >
        <Card title="总览" subtitle="错题库概况">
          <div className="stack" style={{ gap: 16 }}>
            <div className="row" style={{ gap: 24 }}>
              <div style={{ textAlign: 'center' }}>
                <div
                  style={{
                    fontSize: 40,
                    fontWeight: 700,
                    lineHeight: 1.1,
                    color: 'var(--primary)',
                  }}
                >
                  {data.total}
                </div>
                <div className="muted" style={{ fontSize: 12 }}>
                  总题数
                </div>
              </div>
              <div style={{ textAlign: 'center' }}>
                <div
                  style={{
                    fontSize: 40,
                    fontWeight: 700,
                    lineHeight: 1.1,
                    color: data.due_today > 0 ? 'var(--danger)' : 'var(--ok)',
                  }}
                >
                  {data.due_today}
                </div>
                <div className="muted" style={{ fontSize: 12 }}>
                  今日待复习
                </div>
              </div>
            </div>
            <div>
              <Link to="/problems?due=today" className="btn btn-secondary btn-sm">
                去复习
              </Link>
            </div>
          </div>
        </Card>

        <Card title="学科分布" subtitle="按科目统计错题数量">
          <div className="stack" style={{ gap: 10 }}>
            {subjects.map((item, index) => (
              <Bar
                key={item.name}
                name={SUBJECT_LABEL[item.name] ?? item.name}
                count={item.count}
                max={maxCount(subjects)}
                color={index === 0 ? 'var(--accent)' : 'var(--role-correction)'}
              />
            ))}
            {!subjects.length && <span className="muted">暂无学科数据</span>}
          </div>
        </Card>
      </div>

      {/* 第二行：薄弱知识点 TOP 10 */}
      <Card
        title={
          <span>
            <Icon name="Target" size={16} style={{ marginRight: 6, verticalAlign: -2 }} />
            薄弱知识点 TOP {weakPoints.length}
          </span>
        }
        subtitle="按错题数量排序，优先复习这些知识点"
        actions={
          <Link to="/export?scope=weak" className="btn btn-secondary btn-sm">
            <Icon name="Download" size={14} style={{ marginRight: 4 }} />
            导出薄弱点
          </Link>
        }
      >
        {weakPoints.length > 0 ? (
          <div>
            {weakPoints.map((item, index) => (
              <WeakPointItem
                key={item.name}
                rank={index + 1}
                name={item.name}
                count={item.count}
                tagId={tagNameToId.get(item.name)}
              />
            ))}
          </div>
        ) : (
          <div className="muted" style={{ padding: '20px 0', textAlign: 'center' }}>
            暂无知识点数据，请先为题目添加标签。
          </div>
        )}
      </Card>

      {/* 第三行：知识点掌握分布 */}
      <Card
        title={
          <span>
            <Icon name="ChartPie" size={16} style={{ marginRight: 6, verticalAlign: -2 }} />
            知识点掌握分布
          </span>
        }
        subtitle="基于错题数量评估各知识点掌握程度"
      >
        {mastery.total > 0 ? (
          <div className="stack" style={{ gap: 12 }}>
            <DistributionBar
              label="已掌握 (≤2题)"
              count={mastery.mastered}
              total={mastery.total}
              color="var(--ok)"
            />
            <DistributionBar
              label="需巩固 (3-5题)"
              count={mastery.needPractice}
              total={mastery.total}
              color="var(--warn)"
            />
            <DistributionBar
              label="薄弱点 (>5题)"
              count={mastery.weak}
              total={mastery.total}
              color="var(--danger)"
            />
            <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
              说明：知识点下错题越多，说明该知识点越薄弱。建议优先复习"薄弱点"类别的知识。
            </div>
          </div>
        ) : (
          <div className="muted" style={{ padding: '20px 0', textAlign: 'center' }}>
            暂无数据
          </div>
        )}
      </Card>
    </div>
  )
}
