import { useMemo, useState, useEffect } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { Chip } from '../ui/Chip'
import { Tag } from '../ui/Tag'
import { Checkbox } from '../ui/Checkbox'
import { SelectionBar } from '../ui/SelectionBar'
import Latex from '../components/common/Latex'
import { useProblems, useTags } from '../api/queries/problems'
import type { ProblemOut, Verdict } from '../api/queries/problems'
import { useCurrentUser } from '../api/queries/auth'
import { redactSensitiveText } from '../api/client'
import { SUBJECT_OPTIONS as SUBJECTS, subjectLabel } from '../constants/subjects'
import { formatDate } from '../utils/time'

const SIZE = 12

const VERDICTS: { value: Verdict; label: string }[] = [
  { value: 'right', label: '对' },
  { value: 'wrong', label: '错' },
  { value: 'partial', label: '部分对' },
]

const VERDICT_META: Record<Verdict, { label: string; className: string }> = {
  right: { label: '判定：对', className: 'status-success' },
  wrong: { label: '判定：错', className: 'status-danger' },
  partial: { label: '判定：部分对', className: 'status-warning' },
  unknown: { label: '判定：未知', className: 'status-neutral' },
}

const DUE_OPTIONS: { value: '' | 'today' | 'overdue'; label: string }[] = [
  { value: '', label: '全部' },
  { value: 'today', label: '今日' },
  { value: 'overdue', label: '逾期' },
]

interface ProblemCardProps {
  problem: ProblemOut
  selected?: boolean
  onToggle?: (id: string) => void
}

function ProblemCard({ problem, selected = false, onToggle }: ProblemCardProps) {
  const verdict = problem.marks?.[0]?.verdict ?? 'unknown'
  const badge = VERDICT_META[verdict]
  const stem = problem.stem_latex || problem.stem_text || ''

  const handleCheckboxClick = (e: React.MouseEvent) => {
    e.preventDefault()
    e.stopPropagation()
    onToggle?.(problem.id)
  }

  return (
    <Link
      to={`/problems/${problem.id}`}
      className="card problem-card"
      data-selected={selected}
    >
      {onToggle && (
        <div
          onClick={handleCheckboxClick}
          className="problem-card-check"
        >
          <Checkbox
            checked={selected}
            onChange={() => onToggle(problem.id)}
          />
        </div>
      )}
      <div className="grow stack-sm">
        <div className="row-wrap">
          <span className="tag">
            {subjectLabel(problem.subject)}
          </span>
          <span className={`status ${badge.className}`}>
            {badge.label}
          </span>
          <span className="grow" />
          <span className="muted text-xs">
            {formatDate(problem.created_at)}
          </span>
        </div>

        <div className="problem-stem-preview">
          {stem ? (
            <Latex value={stem} block mixed />
          ) : (
            <span className="muted">（无题干文本）</span>
          )}
        </div>

        <div className="row-wrap">
          {(problem.tags ?? []).map((tag) => (
            <Tag key={tag.id} type={tag.type}>
              {tag.name}
            </Tag>
          ))}
          {!(problem.tags ?? []).length && (
            <span className="muted text-sm">
              暂无标签
            </span>
          )}
        </div>
      </div>
    </Link>
  )
}

export default function WrongBook() {
  const navigate = useNavigate()
  const currentUser = useCurrentUser()
  const isAdmin = currentUser.data?.role === 'admin'
  const [subject, setSubject] = useState('')
  const [knowledgeTagId, setKnowledgeTagId] = useState('')
  const [methodTagId, setMethodTagId] = useState('')
  const [verdict, setVerdict] = useState<Verdict | ''>('')
  const [due, setDue] = useState<'' | 'today' | 'overdue'>('')
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)

  // 批量选择状态
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())

  const knowledgeTags = useTags({ type: 'knowledge', status: 'approved' })
  const methodTags = useTags({ type: 'method', status: 'approved' })

  const tagIds = [knowledgeTagId, methodTagId].filter(Boolean)
  const params = useMemo(
    () => ({
      subject: subject || undefined,
      tagIds: tagIds.length ? tagIds : undefined,
      verdict: verdict || undefined,
      due: due || undefined,
      q: q.trim() || undefined,
      page,
      size: SIZE,
    }),
    // tagIds 由两个标量派生，直接展开避免数组引用抖动
    [subject, knowledgeTagId, methodTagId, verdict, due, q, page],
  )

  const problems = useProblems(params)
  const items = problems.data?.items ?? []
  const total = problems.data?.total ?? 0
  const responsePage = problems.data?.page ?? page
  const pageSize = problems.data?.size || SIZE
  const maxPage = Math.max(1, Math.ceil(total / pageSize))
  const hasFilters = Boolean(subject || tagIds.length || verdict || due || q.trim())

  useEffect(() => {
    if (problems.data && !problems.isPlaceholderData && page > maxPage) setPage(maxPage)
  }, [problems.data, problems.isPlaceholderData, page, maxPage])

  // 切换筛选条件时清空选择
  useEffect(() => {
    setSelectedIds(new Set())
  }, [subject, knowledgeTagId, methodTagId, verdict, due, q])

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const selectAll = () => {
    setSelectedIds(new Set(items.map((p) => p.id)))
  }

  const clearSelection = () => {
    setSelectedIds(new Set())
  }

  const handleExportSelected = () => {
    const ids = Array.from(selectedIds).join(',')
    navigate(`/export?ids=${ids}`)
  }

  const handleExportAll = () => {
    navigate('/export')
  }

  const resetPage = () => setPage(1)

  const clearFilters = () => {
    setSubject('')
    setKnowledgeTagId('')
    setMethodTagId('')
    setVerdict('')
    setDue('')
    setQ('')
    resetPage()
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1 className="page-title">错题本</h1>
          <p className="page-desc">按学科、知识点、方法论、判定与到期筛选，点卡片进入详情。</p>
        </div>
        <div className="page-actions">
          <Button variant="secondary" onClick={handleExportAll}>
            导出全部
          </Button>
          <Link to="/stats" className="btn btn-secondary">
            看统计
          </Link>
          {isAdmin ? (
            <Button variant="primary" onClick={() => window.dispatchEvent(new CustomEvent('robustor:open-upload'))}>
              上传试卷
            </Button>
          ) : (
            <Link to="/pick-problems" className="btn btn-primary">从题库选题</Link>
          )}
        </div>
      </div>

      <Card title="筛选" subtitle={`共 ${total} 题`}>
        <div className="stack">
          <div className="row-wrap">
            <span className="muted text-sm">
              学科
            </span>
            <Chip active={!subject} onClick={() => { setSubject(''); resetPage() }}>
              全部
            </Chip>
            {SUBJECTS.map((item) => (
              <Chip
                key={item.value}
                active={subject === item.value}
                onClick={() => {
                  setSubject(subject === item.value ? '' : item.value)
                  resetPage()
                }}
              >
                {item.label}
              </Chip>
            ))}
          </div>

          <div className="row-wrap">
            <select
              value={knowledgeTagId}
              onChange={(event) => {
                setKnowledgeTagId(event.target.value)
                resetPage()
              }}
              className="input input-auto"
              aria-label="知识点"
            >
              <option value="">全部知识点</option>
              {(knowledgeTags.data ?? []).map((tag) => (
                <option key={tag.id} value={tag.id}>
                  {tag.name}
                </option>
              ))}
            </select>

            <select
              value={methodTagId}
              onChange={(event) => {
                setMethodTagId(event.target.value)
                resetPage()
              }}
              className="input input-auto"
              aria-label="方法论"
            >
              <option value="">全部方法论</option>
              {(methodTags.data ?? []).map((tag) => (
                <option key={tag.id} value={tag.id}>
                  {tag.name}
                </option>
              ))}
            </select>

            <span className="grow" />

            <span className="muted text-sm">
              判定
            </span>
            <Chip active={!verdict} onClick={() => { setVerdict(''); resetPage() }}>
              全部
            </Chip>
            {VERDICTS.map((item) => (
              <Chip
                key={item.value}
                active={verdict === item.value}
                onClick={() => {
                  setVerdict(verdict === item.value ? '' : item.value)
                  resetPage()
                }}
              >
                {item.label}
              </Chip>
            ))}
          </div>

          <div className="row-wrap">
            <span className="muted text-sm">
              到期
            </span>
            {DUE_OPTIONS.map((item) => (
              <Chip
                key={item.value || 'all'}
                active={due === item.value}
                onClick={() => {
                  setDue(item.value)
                  resetPage()
                }}
              >
                {item.label}
              </Chip>
            ))}
            <span className="grow" />
            <input
              value={q}
              onChange={(event) => {
                setQ(event.target.value)
                resetPage()
              }}
              placeholder="搜索题干关键词"
              className="input filter-search"
              aria-label="搜索题干关键词"
            />
            {hasFilters && (
              <Button size="sm" variant="ghost" onClick={clearFilters}>
                清除筛选
              </Button>
            )}
          </div>
        </div>
      </Card>

      {/* 批量选择操作栏 */}
      {items.length > 0 && !problems.isPlaceholderData && (
        <SelectionBar
          selectedCount={selectedIds.size}
          totalCount={items.length}
          onSelectAll={selectAll}
          onClearSelection={clearSelection}
          actions={[
            {
              label: '导出选中',
              onClick: handleExportSelected,
              variant: 'primary',
            },
          ]}
        />
      )}

      {problems.isLoading || problems.isPlaceholderData ? (
        <div className="empty">
          <div className="empty-title">加载中…</div>
          <div>正在读取错题列表。</div>
        </div>
      ) : problems.isError ? (
        <div className="empty">
          <div className="empty-title">列表加载失败</div>
          <div>{redactSensitiveText(problems.error.message)}</div>
          <Button size="sm" onClick={() => void problems.refetch()}>重试</Button>
        </div>
      ) : !items.length ? (
        <div className="empty">
          <div className="empty-title">{hasFilters ? '没有匹配的错题' : '错题本还是空的'}</div>
          <div>
            {hasFilters
              ? '换个筛选条件试试，或清除筛选查看全部。'
              : '试卷由老师正式发布后，才能从题库选题。'}
          </div>
          <div className="empty-hint">
            {hasFilters ? (
              <Button size="sm" onClick={clearFilters}>
                清除筛选
              </Button>
            ) : isAdmin ? (
              <Button size="sm" variant="primary" onClick={() => window.dispatchEvent(new CustomEvent('robustor:open-upload'))}>
                上传试卷
              </Button>
            ) : (
              <Link to="/pick-problems" className="btn btn-primary btn-sm">从题库选题</Link>
            )}
          </div>
          <div className="empty-hint">下一步：进入详情看错解 / 订正，并按记得 / 模糊 / 忘了复习。</div>
        </div>
      ) : (
        <>
          <div className="grid-two">
            {items.map((problem) => (
              <ProblemCard
                key={problem.id}
                problem={problem}
                selected={selectedIds.has(problem.id)}
                onToggle={toggleSelect}
              />
            ))}
          </div>

          <nav className="pagination" aria-label="错题分页">
            <span className="pagination-summary">
              第 {responsePage} / {maxPage} 页 · 共 {total} 题
            </span>
            <Button size="sm" onClick={() => setPage(Math.max(1, responsePage - 1))} disabled={responsePage <= 1 || problems.isFetching}>
              上一页
            </Button>
            <Button
              size="sm"
              onClick={() => setPage(Math.min(maxPage, responsePage + 1))}
              disabled={responsePage >= maxPage || problems.isFetching}
            >
              下一页
            </Button>
          </nav>
        </>
      )}
    </div>
  )
}
