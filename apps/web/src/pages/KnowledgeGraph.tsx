import { useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Chip } from '../ui/Chip'
import { Button } from '../ui/Button'
import { Tag } from '../ui/Tag'
import GraphCanvas, { type GraphCanvasHandle } from '../components/knowledge/GraphCanvas'
import {
  useTaxonomyClusters,
  useTaxonomyGraph,
  useTaxonomySummary,
  useTaxonomyTopic,
  useTaxonomyTopics,
} from '../api/queries/taxonomy'
import type {
  TaxonomyCluster,
  TaxonomyDetail,
  TaxonomyGraphParams,
  TaxonomyTopic,
} from '../api/queries/taxonomy'
import { SUBJECT_LABELS } from '../constants/subjects'
import {
  useCreateTag,
  useMergeTags,
  usePendingTags,
  useTags,
} from '../api/queries/settings'
import type { components } from '../api/types'

type TagOut = components['schemas']['TagOut']
type TagType = 'knowledge' | 'method'

function TagVocabulary({ subject }: { subject: string }) {
  const knowledge = useTags('knowledge', 'approved')
  const methods = useTags('method', 'approved')
  const pending = usePendingTags()
  const createTag = useCreateTag()
  const mergeTag = useMergeTags()
  const [query, setQuery] = useState('')
  const [newName, setNewName] = useState('')
  const [newType, setNewType] = useState<TagType>('knowledge')
  const [newSubject, setNewSubject] = useState(subject)
  const [targets, setTargets] = useState<Record<string, string>>({})
  const [notice, setNotice] = useState('')

  useEffect(() => {
    if (subject) setNewSubject(subject)
  }, [subject])

  const approved = [...(knowledge.data ?? []), ...(methods.data ?? [])]
  const grouped = new Map<string, TagOut[]>()
  for (const tag of approved) {
    const key = tag.subject ?? ''
    const list = grouped.get(key) ?? []
    list.push(tag)
    grouped.set(key, list)
  }
  const groups = Array.from(grouped.entries()).sort(([a], [b]) => {
    if (a === subject) return -1
    if (b === subject) return 1
    return (SUBJECT_LABELS[a] ?? (a || '未分类')).localeCompare(SUBJECT_LABELS[b] ?? (b || '未分类'), 'zh-CN')
  })
  const search = query.trim()
  const tagsByType: Record<TagType, TagOut[]> = {
    knowledge: knowledge.data ?? [],
    method: methods.data ?? [],
  }

  return (
    <div className="kg-section">
      <div className="kg-section-title">
        标签词表
        <span className="kg-count">{approved.length} 个已通过</span>
      </div>
      <input
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        placeholder="搜索词表"
        className="kg-input"
      />
      <div className="kg-vocabulary-groups">
        {groups.map(([key, list]) => {
          const visible = list.filter((tag) => !search || tag.name.includes(search))
          if (!visible.length) return null
          return (
            <details key={key || 'unassigned'} open={key === subject || (!subject && key === groups[0]?.[0])}>
              <summary className="kg-vocabulary-subject">
                <span>{SUBJECT_LABELS[key] ?? (key || '未分类')}</span>
                <span className="kg-count">{visible.length}</span>
              </summary>
              <div className="kg-vocabulary-tags">
                {visible.map((tag) => (
                  <span key={tag.id} className="kg-vocabulary-tag" title={tag.type === 'knowledge' ? '知识点' : '方法论'}>
                    <i>{tag.type === 'knowledge' ? '知' : '法'}</i>{tag.name}
                  </span>
                ))}
              </div>
            </details>
          )
        })}
        {!groups.some(([, list]) => list.some((tag) => !search || tag.name.includes(search))) && (
          <div className="kg-count kg-empty-row">没有匹配的已通过标签</div>
        )}
      </div>

      <details className="kg-vocabulary-tools">
        <summary className="kg-vocabulary-subject">
          <span>待审核与新建</span>
          <span className="kg-count">{pending.data?.length ?? 0}</span>
        </summary>
        <div className="kg-vocabulary-manage">
          {pending.isLoading ? (
            <span className="kg-count">加载中…</span>
          ) : !pending.data?.length ? (
            <span className="kg-count">待审池为空</span>
          ) : (
            pending.data.map((tag) => {
              const destinations = tagsByType[tag.type as TagType] ?? []
              return (
                <div key={tag.id} className="kg-pending-tag">
                  <div className="kg-pending-name">
                    <Tag type="pending">{tag.name}</Tag>
                    <span className="kg-count">{SUBJECT_LABELS[tag.subject ?? ''] ?? (tag.subject || '未分类')}</span>
                  </div>
                  <select
                    value={targets[tag.id] ?? ''}
                    aria-label={`把 ${tag.name} 合并到`}
                    onChange={(event) => setTargets((prev) => ({ ...prev, [tag.id]: event.target.value }))}
                    className="kg-select"
                  >
                    <option value="">合并到已通过标签…</option>
                    {destinations.map((item) => (
                      <option key={item.id} value={item.id}>{item.name}</option>
                    ))}
                  </select>
                  <Button
                    size="sm"
                    disabled={!targets[tag.id] || mergeTag.isPending}
                    onClick={() => mergeTag.mutate(
                      { from_id: tag.id, to_id: targets[tag.id] },
                      { onSuccess: (merged) => setNotice(`已把「${tag.name}」合并到「${merged.name}」。`) },
                    )}
                  >
                    合并
                  </Button>
                </div>
              )
            })
          )}
          <div className="kg-vocabulary-create">
            <input value={newName} onChange={(event) => setNewName(event.target.value)} placeholder="新标签名" className="kg-input" />
            <select value={newSubject} onChange={(event) => setNewSubject(event.target.value)} className="kg-select">
              <option value="">未分类</option>
              {Object.entries(SUBJECT_LABELS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
            <div className="row-wrap" style={{ gap: 6 }}>
              <select value={newType} onChange={(event) => setNewType(event.target.value as TagType)} className="kg-select">
                <option value="knowledge">知识点</option>
                <option value="method">方法论</option>
              </select>
              <Button
                size="sm"
                disabled={!newName.trim() || createTag.isPending}
                onClick={() => createTag.mutate(
                  { type: newType, name: newName.trim(), subject: newSubject || null },
                  { onSuccess: (tag) => { setNewName(''); setNotice(`「${tag.name}」已进入待审。`) } },
                )}
              >
                提交
              </Button>
            </div>
          </div>
          {notice && <span className="kg-count" style={{ color: 'var(--ok)' }}>{notice}</span>}
        </div>
      </details>
    </div>
  )
}

const CN_NUM = ['一', '二', '三', '四', '五', '六', '七', '八', '九']

const TYPE_LABEL: Record<string, string> = {
  conceptual: '概念',
  procedural: '程序性',
  representational: '表征',
  strategic: '策略',
}

const TYPE_LEGEND = [
  { type: 'conceptual', label: '概念', color: '#2f5bd7' },
  { type: 'procedural', label: '程序性', color: '#0e8f7e' },
  { type: 'representational', label: '表征', color: '#7c3aed' },
  { type: 'strategic', label: '策略', color: '#c27c0e' },
  { type: 'other', label: '其他', color: '#8a8378' },
]

const BOOK_RE =
  /^(选择性必修[一二三四五六七八九十\d]*|选必[一二三四五六七八九十\d]*|必修第?[一二三四五六七八九十\d]*册?)\s*/

function bookOf(chapter: string | null): string | null {
  if (!chapter) return null
  const match = chapter.match(BOOK_RE)
  return match ? match[1] : null
}

function gradeLabel(grade: number | null, book?: string | null): string {
  if (grade == null) return '未分级'
  if (grade <= 9) return `${CN_NUM[grade - 1] ?? grade}年级`
  return book || `高中 G${grade}`
}

function TopicDetail({ topic, onPick }: { topic: TaxonomyDetail; onPick: (id: string) => void }) {
  const [showAnswer, setShowAnswer] = useState(false)
  const [showAllAncestors, setShowAllAncestors] = useState(false)
  const diagnostic = topic.diagnostic_question
  const ancestors = showAllAncestors ? topic.ancestors : topic.ancestors.slice(0, 12)

  return (
    <div className="stack" style={{ gap: 18 }}>
      <div>
        <div className="kg-node-name">{topic.name}</div>
        <div className="kg-node-sub">
          {SUBJECT_LABELS[topic.subject ?? ''] ?? topic.subject ?? '未分类'} ·{' '}
          {gradeLabel(topic.grade, bookOf(topic.chapter))}
          {topic.semester ? ` · ${topic.semester}` : ''}
        </div>
      </div>

      <div className="row-wrap" style={{ gap: 6 }}>
        {topic.subject && <Chip>{SUBJECT_LABELS[topic.subject] ?? topic.subject}</Chip>}
        {topic.domain && <Chip>{topic.domain}</Chip>}
        {topic.cluster && (
          <Chip>{topic.cluster_parent ? `${topic.cluster_parent} / ${topic.cluster}` : topic.cluster}</Chip>
        )}
        {topic.topic_type && <Chip>{TYPE_LABEL[topic.topic_type] ?? topic.topic_type}</Chip>}
        <Chip title={topic.external_id}>{topic.external_id}</Chip>
      </div>

      {topic.chapter && (
        <div className="kg-node-chapter" title={topic.chapter}>
          {topic.chapter}
        </div>
      )}

      {topic.description && (
        <section>
          <div className="kg-detail-title">知识点说明</div>
          <p style={{ margin: 0, color: 'var(--ink-2)', fontSize: 13 }}>{topic.description}</p>
        </section>
      )}

      {topic.mastery_criteria.length > 0 && (
        <section>
          <div className="kg-detail-title">掌握标准</div>
          <ul style={{ margin: 0, paddingLeft: 18, color: 'var(--ink-2)', fontSize: 13 }}>
            {topic.mastery_criteria.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      )}

      {diagnostic?.question && (
        <section className="kg-diagnostic">
          <div className="kg-detail-title">诊断题</div>
          <div style={{ fontSize: 13 }}>{diagnostic.question}</div>
          {diagnostic.answer && (
            <div style={{ marginTop: 8 }}>
              {showAnswer ? (
                <div style={{ color: 'var(--ok)', fontSize: 13 }}>答案：{diagnostic.answer}</div>
              ) : (
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setShowAnswer(true)}
                >
                  显示答案
                </button>
              )}
            </div>
          )}
        </section>
      )}

      <section>
        <div className="kg-detail-title">直接先修（{topic.prerequisites.length}）</div>
        {topic.prerequisites.length ? (
          <div className="row-wrap" style={{ gap: 6 }}>
            {topic.prerequisites.map((item) => (
              <Chip key={item.id} onClick={() => onPick(item.id)} title={item.reason || undefined}>
                {item.name}
                <span className="muted" style={{ fontSize: 11 }}>
                  {item.strength === 'hard' ? '强' : '弱'}
                </span>
              </Chip>
            ))}
          </div>
        ) : (
          <span className="muted" style={{ fontSize: 13 }}>
            无先修依赖（起点知识点）
          </span>
        )}
      </section>

      <section>
        <div className="kg-detail-title">后继知识点（{topic.dependents.length}）</div>
        {topic.dependents.length ? (
          <div className="row-wrap" style={{ gap: 6 }}>
            {topic.dependents.map((item) => (
              <Chip key={item.id} onClick={() => onPick(item.id)}>
                {item.name}
              </Chip>
            ))}
          </div>
        ) : (
          <span className="muted" style={{ fontSize: 13 }}>
            暂无后继
          </span>
        )}
      </section>

      {topic.ancestors.length > 0 && (
        <section>
          <div className="kg-detail-title">完整前置链（{topic.ancestors.length}）</div>
          <div className="row-wrap" style={{ gap: 6 }}>
            {ancestors.map((item) => (
              <Chip key={item.id} onClick={() => onPick(item.id)} title={item.chapter ?? undefined}>
                {item.name}
              </Chip>
            ))}
            {topic.ancestors.length > ancestors.length && (
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setShowAllAncestors(true)}
              >
                展开全部
              </button>
            )}
          </div>
        </section>
      )}
    </div>
  )
}

export default function KnowledgeGraph() {
  const [searchParams, setSearchParams] = useSearchParams()
  const selectedId = searchParams.get('topic') ?? undefined
  const [subject, setSubject] = useState('')
  const [clusterParent, setClusterParent] = useState('')
  const [grade, setGrade] = useState('')
  const [clusterId, setClusterId] = useState('')
  const [q, setQ] = useState('')
  const [view, setView] = useState<'graph' | 'tree'>('graph')
  const [mode, setMode] = useState<'full' | 'local'>('full')
  const [toolSearch, setToolSearch] = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  const [openChapters, setOpenChapters] = useState<Record<string, boolean>>({})
  const canvasRef = useRef<GraphCanvasHandle | null>(null)

  const summary = useTaxonomySummary()
  const topics = useTaxonomyTopics({})
  const clusters = useTaxonomyClusters(subject || undefined)
  const detail = useTaxonomyTopic(selectedId)

  const pick = (id: string) => setSearchParams({ topic: id })

  const jump = (topic: TaxonomyTopic) => {
    if (topic.subject && topic.subject !== subject) {
      setSubject(topic.subject)
      setClusterParent('')
      setGrade('')
      setClusterId('')
    }
    pick(topic.id)
    setToolSearch(topic.name)
    setSearchOpen(false)
  }

  // 从题目详情等外部入口跳进来时，自动切到该知识点所属学科
  useEffect(() => {
    if (detail.data?.subject && detail.data.subject !== subject) {
      setSubject(detail.data.subject)
      setClusterParent('')
      setGrade('')
      setClusterId('')
    }
  }, [detail.data?.subject])

  const subjectTopics = useMemo(
    () => (topics.data ?? []).filter((topic) => !subject || topic.subject === subject),
    [topics.data, subject],
  )

  const subjectFacets = useMemo(() => {
    const map = new Map<string, number>()
    for (const topic of topics.data ?? []) {
      if (!topic.subject) continue
      map.set(topic.subject, (map.get(topic.subject) ?? 0) + 1)
    }
    return Array.from(map.entries()).sort((a, b) => b[1] - a[1])
  }, [topics.data])

  const primaryClusters = useMemo(() => {
    const map = new Map<string, number>()
    for (const item of clusters.data ?? []) {
      map.set(item.parent, (map.get(item.parent) ?? 0) + item.count)
    }
    return Array.from(map.entries())
  }, [clusters.data])

  const gradeFacets = useMemo(() => {
    const map = new Map<number, { count: number; book: string | null }>()
    for (const topic of subjectTopics) {
      if (topic.grade == null) continue
      const entry = map.get(topic.grade)
      if (entry) entry.count += 1
      else map.set(topic.grade, { count: 1, book: bookOf(topic.chapter) })
    }
    return Array.from(map.entries()).sort((a, b) => a[0] - b[0])
  }, [subjectTopics])

  const scopedTopics = useMemo(() => {
    const gradeNum = grade ? Number(grade) : null
    return subjectTopics.filter((topic) => {
      if (clusterParent && topic.cluster_parent !== clusterParent) return false
      if (gradeNum !== null && topic.grade !== gradeNum) return false
      return true
    })
  }, [subjectTopics, clusterParent, grade])

  const clusterList = useMemo(
    () => (clusters.data ?? []).filter((item) => !clusterParent || item.parent === clusterParent),
    [clusters.data, clusterParent],
  )
  const activeCluster: TaxonomyCluster | undefined = clusterList.find(
    (item) => item.id === clusterId,
  )

  const filtered = useMemo(() => {
    const keyword = q.trim()
    return scopedTopics.filter((topic) => {
      if (activeCluster && topic.cluster !== activeCluster.name) return false
      if (!keyword) return true
      return `${topic.name} ${topic.chapter ?? ''}`.includes(keyword)
    })
  }, [scopedTopics, activeCluster, q])

  // 树形视图按年级合并，单元顺序不参与分组
  const treeGroups = useMemo(() => {
    const map = new Map<string, TaxonomyTopic[]>()
    for (const topic of filtered) {
      const book = topic.grade != null && topic.grade >= 10 ? bookOf(topic.chapter) : null
      const label = gradeLabel(topic.grade, book)
      const list = map.get(label)
      if (list) list.push(topic)
      else map.set(label, [topic])
    }
    return Array.from(map.entries())
  }, [filtered])

  const graphParams = useMemo<TaxonomyGraphParams | undefined>(() => {
    if (mode === 'local') {
      return selectedId ? { focus: selectedId, depth: 1 } : undefined
    }
    if (!subject) return undefined
    return {
      subject,
      parent: clusterParent || undefined,
      grade: grade ? Number(grade) : undefined,
      cluster: clusterId || undefined,
      q: q.trim() || undefined,
      limit: 160,
    }
  }, [mode, selectedId, subject, clusterParent, grade, clusterId, q])

  const graph = useTaxonomyGraph(graphParams)

  const suggestions = useMemo(() => {
    const keyword = toolSearch.trim()
    if (!keyword) return []
    return (topics.data ?? [])
      .filter((topic) => topic.name.includes(keyword))
      .slice(0, 8)
  }, [topics.data, toolSearch])

  const meta = summary.data
  const graphNodes = graph.data?.nodes ?? []
  const graphEdges = graph.data?.edges ?? []
  const localTitle = detail.data?.name ?? '主干视图'
  const canvasTitle =
    mode === 'local'
      ? selectedId
        ? localTitle
        : '主干视图'
      : activeCluster
        ? `${SUBJECT_LABELS[subject] ?? '全部'} · ${activeCluster.parent} / ${activeCluster.name}`
        : `${SUBJECT_LABELS[subject] ?? '全部'} · ${
            clusterParent ||
            (grade
              ? gradeLabel(Number(grade), gradeFacets.find(([v]) => String(v) === grade)?.[1].book)
              : '图谱总览')
          }`
  const canvasMeta =
    mode === 'local'
      ? selectedId
        ? `直接先修 ${detail.data?.prerequisites.length ?? 0} · 后继 ${
            detail.data?.dependents.length ?? 0
          } · 邻域 ${graphNodes.length} 个知识点`
        : '先在图中或左侧选择一个知识点'
      : graph.data
        ? `${graphNodes.length} 个知识点 · ${graphEdges.length} 条先修关系${
            graph.data.truncated ? `（共 ${graph.data.total} 个，已截断）` : ''
          }`
        : '正在加载图谱数据…'

  const handleSelect = (id: string) => {
    const topic = (topics.data ?? []).find((item) => item.id === id)
    if (topic) jump(topic)
    else pick(id)
  }

  return (
    <div className="kg-layout">
      <aside className="kg-panel kg-side">
        <div className="kg-side-head">
          <div className="kg-eyebrow">KNOWLEDGE GRAPH</div>
          <h1>图谱浏览</h1>
          <p>按学科、主题与年级浏览知识结构</p>
        </div>

        <div className="kg-side-body">
          <div className="kg-section">
            <div className="kg-section-title">学科</div>
            <select
              value={subject}
              onChange={(event) => {
                setSubject(event.target.value)
                setClusterParent('')
                setGrade('')
                setClusterId('')
                setOpenChapters({})
                setToolSearch('')
              }}
              className="kg-select"
            >
              <option value="">请选择学科</option>
              {(subjectFacets.length
                ? subjectFacets
                : Object.keys(SUBJECT_LABELS).map((key) => [key, 0] as [string, number])
              ).map(([key, count]) => (
                <option key={key} value={key}>
                  {SUBJECT_LABELS[key] ?? key}（{count}）
                </option>
              ))}
            </select>
          </div>

          {subject && (
            <>
              <div className="kg-section">
                <div className="kg-section-title">筛选</div>
                <div className="kg-filter">
                  <input
                    value={q}
                    onChange={(event) => setQ(event.target.value)}
                    placeholder="搜索知识点"
                    className="kg-input"
                  />
                  <select
                    value={clusterParent}
                    onChange={(event) => {
                      setClusterParent(event.target.value)
                      setClusterId('')
                    }}
                    className="kg-select"
                  >
                    <option value="">全部一级簇</option>
                    {primaryClusters.map(([value, count]) => (
                      <option key={value} value={value}>
                        {value}（{count}）
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            </>
          )}

          {subject && clusterParent && (
            <div className="kg-section">
              <div className="kg-section-title">
                二级簇 <span className="kg-count">{clusterList.length} 个</span>
              </div>
              <div className="kg-tree-list">
                {clusterList.length > 0 ? (
                  <>
                    <button
                      type="button"
                      className={`kg-tree-item${clusterId ? '' : ' active'}`}
                      onClick={() => setClusterId('')}
                    >
                      <span className="kg-tree-label">全部二级簇</span>
                      <span className="kg-count">
                        {clusterList.reduce((sum, item) => sum + item.count, 0)}
                      </span>
                    </button>
                    {clusterList.map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        className={`kg-tree-item${clusterId === item.id ? ' active' : ''}`}
                        title={`${item.parent} / ${item.name}`}
                        onClick={() => setClusterId(clusterId === item.id ? '' : item.id)}
                      >
                        <span className="kg-tree-label">{item.name}</span>
                        <span className="kg-count">{item.count}</span>
                      </button>
                    ))}
                  </>
                ) : (
                  <div className="kg-count kg-empty-row">该一级簇暂无二级分组</div>
                )}
              </div>
            </div>
          )}

          {subject && (
            <div className="kg-section">
              <div className="kg-section-title">
                年级 <span className="kg-count">{gradeFacets.length} 个</span>
              </div>
            <div className="kg-tree-list">
              <button
                type="button"
                className={`kg-tree-item${grade ? '' : ' active'}`}
                onClick={() => setGrade('')}
              >
                <span className="kg-tree-label">全部年级</span>
                <span className="kg-count">{subjectTopics.length}</span>
              </button>
              {gradeFacets.map(([value, info]) => (
                <button
                  key={value}
                  type="button"
                  className={`kg-tree-item${grade === String(value) ? ' active' : ''}`}
                  onClick={() => setGrade(grade === String(value) ? '' : String(value))}
                >
                  <span className="kg-tree-label">{gradeLabel(value, info.book)}</span>
                  <span className="kg-count">{info.count}</span>
                </button>
              ))}
            </div>
            </div>
          )}

          <TagVocabulary subject={subject} />
        </div>

        <div className="kg-side-foot">
          <div>
            {filtered.length} / {scopedTopics.length} 个知识点 · {meta?.edges ?? 0} 条先修关系
          </div>
          <div>
            {meta ? `来源 cn-math-taxonomy（${meta.license}）` : '正在载入数据…'}
            {meta?.source && (
              <>
                {' · '}
                <a href={meta.source} target="_blank" rel="noreferrer">
                  数据来源
                </a>
              </>
            )}
          </div>
        </div>
      </aside>

      <section className="kg-panel kg-workspace">
        {!subject ? (
          <div className="kg-choose">
            <strong>请选择学科</strong>
            <span>在左侧选择学科后，这里会显示对应的图谱视图与树形视图。</span>
          </div>
        ) : (
          <>
            <div className="kg-toolbar">
          <div className="kg-toolbar-left">
            <div className="kg-view-toggle">
              <button
                type="button"
                className={`kg-view-btn${view === 'graph' ? ' active' : ''}`}
                onClick={() => setView('graph')}
              >
                图谱视图
              </button>
              <button
                type="button"
                className={`kg-view-btn${view === 'tree' ? ' active' : ''}`}
                onClick={() => setView('tree')}
              >
                树形视图
              </button>
            </div>
            <div className="kg-toolbar-search">
              <input
                value={toolSearch}
                onChange={(event) => {
                  setToolSearch(event.target.value)
                  setSearchOpen(true)
                }}
                onFocus={() => setSearchOpen(true)}
                onBlur={() => window.setTimeout(() => setSearchOpen(false), 120)}
                placeholder="快速定位知识点"
                className="kg-input"
              />
              {searchOpen && suggestions.length > 0 && (
                <div className="kg-search-results">
                  {suggestions.map((topic) => (
                    <button
                      key={topic.id}
                      type="button"
                      className="kg-search-item"
                      onMouseDown={(event) => event.preventDefault()}
                      onClick={() => jump(topic)}
                    >
                      <strong>{topic.name}</strong>
                      <span>
                        {SUBJECT_LABELS[topic.subject ?? ''] ?? topic.subject ?? ''} ·{' '}
                        {gradeLabel(topic.grade, bookOf(topic.chapter))}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
            <span className="kg-count">
              {mode === 'local'
                ? `${graphNodes.length} 节点 / ${graphEdges.length} 关系`
                : graph.data
                  ? `${graphNodes.length} 节点 / ${graphEdges.length} 关系`
                  : '加载中…'}
            </span>
          </div>

          <div className="kg-toolbar-right">
            <button
              type="button"
              className={`kg-tool-btn${mode === 'local' ? ' active' : ''}`}
              onClick={() => setMode('local')}
            >
              主干视图
            </button>
            <button
              type="button"
              className={`kg-tool-btn${mode === 'full' ? ' active' : ''}`}
              onClick={() => setMode('full')}
            >
              完整视图
            </button>
            <div className="kg-zoom">
              <button
                type="button"
                className="kg-tool-btn"
                title="缩小"
                onClick={() => canvasRef.current?.zoomOut()}
              >
                −
              </button>
              <button
                type="button"
                className="kg-tool-btn"
                title="放大"
                onClick={() => canvasRef.current?.zoomIn()}
              >
                +
              </button>
              <button
                type="button"
                className="kg-tool-btn"
                title="重置视图"
                onClick={() => canvasRef.current?.reset()}
              >
                ↻
              </button>
            </div>
          </div>
        </div>

        <div className="kg-canvas-wrap">
          <div className="kg-canvas-title">
            <strong>{canvasTitle}</strong>
            <span>{canvasMeta}</span>
          </div>

          {view === 'graph' ? (
            <GraphCanvas
              ref={canvasRef}
              nodes={graphNodes}
              edges={graphEdges}
              selectedId={selectedId}
              onSelect={handleSelect}
            />
          ) : (
            <div className="kg-tree-stage">
              <div className="kg-tree-book">
                <div className="kg-tree-book-title">
                  {SUBJECT_LABELS[subject] ?? '全部'} · 知识结构
                </div>
                {treeGroups.map(([key, list], index) => {
                  const containsSelected = Boolean(selectedId && list.some((t) => t.id === selectedId))
                  const open = openChapters[key] ?? (containsSelected || (index < 2 && !selectedId))
                  return (
                    <div key={key} className="kg-tree-group">
                      <button
                        type="button"
                        className="kg-tree-group-head"
                        onClick={() =>
                          setOpenChapters((current) => ({ ...current, [key]: !open }))
                        }
                      >
                        <span className={`kg-chevron${open ? ' open' : ''}`}>▹</span>
                        <span className="kg-tree-group-name">{key}</span>
                        <span className="kg-count">{list.length}</span>
                      </button>
                      {open && (
                        <div className="kg-tree-leaves">
                          {list.map((topic) => (
                            <button
                              key={topic.id}
                              type="button"
                              className={`kg-leaf${topic.id === selectedId ? ' active' : ''}`}
                              title={topic.chapter ?? topic.name}
                              onClick={() => jump(topic)}
                            >
                              {topic.name}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  )
                })}
                {!treeGroups.length && <div className="kg-tree-empty">没有匹配的知识点</div>}
              </div>
            </div>
          )}

          {view === 'graph' && (
            <>
              <div className="kg-legend">
                {TYPE_LEGEND.map((item) => (
                  <span key={item.type}>
                    <i style={{ background: item.color }} />
                    {item.label}
                  </span>
                ))}
                <span className="kg-legend-links">
                  <i className="kg-legend-line" />
                  强先修
                  <i className="kg-legend-line dashed" />
                  弱先修
                </span>
              </div>
              {!graphNodes.length && (
                <div className="kg-canvas-empty">
                  {mode === 'local' && !selectedId
                    ? '请选择一个知识点查看其主干关系'
                    : graph.isLoading
                      ? '正在载入图谱…'
                      : graph.isError
                        ? '图谱数据加载失败，请稍后重试'
                        : '没有符合当前条件的节点'}
                </div>
              )}
            </>
          )}

          <div className="kg-hint">
            {view === 'graph' ? '单击节点查看详情 · 拖动平移 · 滚轮缩放' : '展开年级查看知识点 · 单击选中'}
          </div>
        </div>
          </>
        )}
      </section>

      <aside className="kg-panel kg-details">
        <div className="kg-details-head">
          <div className="kg-eyebrow">NODE DETAILS</div>
          <h2>节点信息</h2>
          <p>点击图中节点查看属性与直接关系</p>
        </div>
        <div className="kg-details-body">
          {!selectedId && (
            <div className="kg-details-empty">
              请选择一个知识点节点。
              <span>也可以从左侧年级/主题或题目详情的知识点跳转进入。</span>
            </div>
          )}
          {selectedId && detail.isLoading && (
            <div className="kg-details-empty">加载中…</div>
          )}
          {selectedId && detail.isError && (
            <div className="kg-details-empty">
              该知识点不在图谱中。
              <span>可能来自手工标签或种子词表，尚未关联到学科图谱；请从左侧年级/主题或图中选择其他知识点。</span>
            </div>
          )}
          {detail.data && (
            <TopicDetail key={detail.data.id} topic={detail.data} onPick={pick} />
          )}
        </div>
      </aside>
    </div>
  )
}
