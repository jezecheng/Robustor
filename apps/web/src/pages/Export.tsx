import { useState, useMemo, useEffect } from 'react'
import { useSearchParams, Link } from 'react-router-dom'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { Icon } from '../ui/Icon'
import { CardPreview, ExportConfig, type ExportConfigValue } from '../components/export'
import {
  useExportPreview,
  useExportAnki,
  type ExportFilter,
  type ExportConfig as ExportConfigType,
} from '../api/queries/export'
import { useTags, type TagOut } from '../api/queries/problems'
import { useDocuments, type DocumentListItem } from '../api/queries/documents'
import { useStats } from '../api/queries/stats'

type ExportScope = 'all' | 'subject' | 'knowledge' | 'document' | 'weak' | 'custom'

const SUBJECTS = [
  { value: 'math', label: '数学' },
  { value: 'physics', label: '物理' },
  { value: 'chemistry', label: '化学' },
]

const DEFAULT_CONFIG: ExportConfigValue = {
  front: ['stem', 'images'],
  back: ['answer', 'wrong', 'knowledge'],
  groupBy: 'knowledge',
  includeTags: true,
}

function convertConfig(value: ExportConfigValue): ExportConfigType {
  return {
    front: value.front,
    back: value.back,
    group_by: value.groupBy,
    include_tags: value.includeTags,
  }
}

export default function Export() {
  const [searchParams] = useSearchParams()
  const idsParam = searchParams.get('ids')
  const initialIds = useMemo(() => (idsParam ? idsParam.split(',') : []), [idsParam])

  const [scope, setScope] = useState<ExportScope>(initialIds.length > 0 ? 'custom' : 'all')
  const [scopeValue, setScopeValue] = useState<string>('')
  const [customIds] = useState<string[]>(initialIds)
  const [config, setConfig] = useState<ExportConfigValue>(DEFAULT_CONFIG)
  const [deckName, setDeckName] = useState('错题卡片')

  const { data: stats } = useStats()
  const { data: tags } = useTags({ type: 'knowledge' })
  const { data: documents } = useDocuments()

  // Reset scopeValue when scope changes
  useEffect(() => {
    if (scope === 'subject') {
      setScopeValue('math')
    } else if (scope === 'knowledge' && tags?.length) {
      setScopeValue(tags[0].id)
    } else if (scope === 'document' && documents?.length) {
      setScopeValue(documents[0].id)
    } else {
      setScopeValue('')
    }
  }, [scope, tags, documents])

  const filter = useMemo((): ExportFilter | undefined => {
    switch (scope) {
      case 'all':
        return undefined
      case 'subject':
        return scopeValue ? { subject: scopeValue } : undefined
      case 'knowledge':
        return scopeValue ? { tag_ids: [scopeValue] } : undefined
      case 'weak':
        return { weak_only: true }
      case 'document':
      case 'custom':
        return undefined
      default:
        return undefined
    }
  }, [scope, scopeValue])

  const problemIds = useMemo((): string[] | undefined => {
    if (scope === 'custom' && customIds.length > 0) {
      return customIds
    }
    return undefined
  }, [scope, customIds])

  const previewEnabled = scope === 'custom' ? customIds.length > 0 : true
  const { data: preview, isLoading: previewLoading } = useExportPreview(
    { problem_ids: problemIds, filter, config: convertConfig(config) },
    previewEnabled
  )

  const exportMutation = useExportAnki()

  const handleExport = () => {
    exportMutation.mutate({
      problem_ids: problemIds,
      filter,
      config: convertConfig(config),
      deck_name: deckName,
    })
  }

  const getScopeLabel = () => {
    switch (scope) {
      case 'all':
        return `全部错题 (${stats?.total ?? 0} 题)`
      case 'subject': {
        const subj = SUBJECTS.find((s) => s.value === scopeValue)
        return `按科目 - ${subj?.label || '选择科目'}`
      }
      case 'knowledge': {
        const tag = tags?.find((t) => t.id === scopeValue)
        return `按知识点 - ${tag?.name || '选择知识点'}`
      }
      case 'document': {
        const doc = documents?.find((d) => d.id === scopeValue)
        return `按试卷 - ${doc?.source_name || '选择试卷'}`
      }
      case 'weak':
        return `仅薄弱点 (${stats?.due_today ?? 0} 题)`
      case 'custom':
        return `自定义选择 (${customIds.length} 题)`
      default:
        return '选择导出范围'
    }
  }

  return (
    <div className="page export-page">
      <div className="page-head">
        <div>
          <h1 className="page-title">
            <Icon name="Download" size={22} style={{ marginRight: 8, verticalAlign: -3 }} />
            导出 Anki 卡片
          </h1>
          <p className="page-desc">将错题导出为 Anki 卡片，方便使用间隔重复进行复习</p>
        </div>
      </div>

      <div className="export-layout">
        <div className="export-config-panel">
          {/* 范围选择 */}
          <Card title="选择导出范围">
            <div className="export-scope-list">
              <ScopeOption
                label={`全部错题 (${stats?.total ?? 0} 题)`}
                checked={scope === 'all'}
                onChange={() => setScope('all')}
              />
              <ScopeOption
                label="按科目"
                checked={scope === 'subject'}
                onChange={() => setScope('subject')}
              >
                {scope === 'subject' && (
                  <select
                    className="export-select"
                    value={scopeValue}
                    onChange={(e) => setScopeValue(e.target.value)}
                  >
                    {SUBJECTS.map((s) => (
                      <option key={s.value} value={s.value}>
                        {s.label}
                      </option>
                    ))}
                  </select>
                )}
              </ScopeOption>
              <ScopeOption
                label="按知识点"
                checked={scope === 'knowledge'}
                onChange={() => setScope('knowledge')}
              >
                {scope === 'knowledge' && tags && (
                  <select
                    className="export-select"
                    value={scopeValue}
                    onChange={(e) => setScopeValue(e.target.value)}
                  >
                    {tags.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name}
                      </option>
                    ))}
                  </select>
                )}
              </ScopeOption>
              <ScopeOption
                label="按试卷"
                checked={scope === 'document'}
                onChange={() => setScope('document')}
              >
                {scope === 'document' && documents && (
                  <select
                    className="export-select"
                    value={scopeValue}
                    onChange={(e) => setScopeValue(e.target.value)}
                  >
                    {documents.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.source_name}
                      </option>
                    ))}
                  </select>
                )}
              </ScopeOption>
              <ScopeOption
                label={`仅薄弱点 (${stats?.due_today ?? 0} 题待复习)`}
                checked={scope === 'weak'}
                onChange={() => setScope('weak')}
              />
              <ScopeOption
                label={`自定义选择 (${customIds.length} 题)`}
                checked={scope === 'custom'}
                onChange={() => setScope('custom')}
                disabled={customIds.length === 0}
              >
                {scope !== 'custom' && customIds.length === 0 && (
                  <Link to="/problems" className="export-scope-link">
                    去错题本勾选 →
                  </Link>
                )}
              </ScopeOption>
            </div>
          </Card>

          {/* 卡片配置 */}
          <Card title="卡片格式设置">
            <ExportConfig value={config} onChange={setConfig} />
          </Card>

          {/* 牌组名称 */}
          <Card title="牌组名称">
            <input
              type="text"
              className="export-input"
              placeholder="输入 Anki 牌组名称"
              value={deckName}
              onChange={(e) => setDeckName(e.target.value)}
            />
          </Card>

          {/* 导出按钮 */}
          <Button
            variant="primary"
            size="lg"
            className="export-btn"
            onClick={handleExport}
            disabled={exportMutation.isPending || (preview?.count ?? 0) === 0}
          >
            {exportMutation.isPending ? (
              <>
                <Icon name="LoaderCircle" size={18} className="export-spinner" />
                正在导出...
              </>
            ) : (
              <>
                <Icon name="Download" size={18} />
                导出 .apkg 文件
              </>
            )}
          </Button>
          {exportMutation.isError && (
            <div className="export-error">
              <Icon name="TriangleExclamationPoint" size={14} />
              {exportMutation.error?.message || '导出失败，请重试'}
            </div>
          )}
          {exportMutation.isSuccess && (
            <div className="export-success">
              <Icon name="CircleCheck" size={14} />
              导出成功！
            </div>
          )}
        </div>

        {/* 预览区 */}
        <div className="export-preview-panel">
          <Card
            title="卡片预览"
            subtitle={
              previewLoading
                ? '加载中...'
                : preview
                  ? `共 ${preview.count} 张卡片`
                  : '无数据'
            }
          >
            {previewLoading ? (
              <div className="export-preview-loading">
                <Icon name="LoaderCircle" size={24} className="export-spinner" />
                <span>正在生成预览...</span>
              </div>
            ) : preview?.sample ? (
              <div className="export-preview-content">
                <CardPreview
                  front={{
                    stem: preview.sample.front_html,
                    subject: scope === 'subject' ? scopeValue : undefined,
                  }}
                  back={{
                    answer: preview.sample.back_html,
                  }}
                />
                <div className="export-preview-hint">
                  <Icon name="Info" size={14} />
                  <span>这是第一张卡片的预览效果，实际导出时所有卡片都将遵循相同格式</span>
                </div>
              </div>
            ) : (
              <div className="export-preview-empty">
                <Icon name="CircleQuestionMark" size={40} />
                <span>暂无卡片可预览</span>
                <p>请先选择导出范围</p>
              </div>
            )}
          </Card>

          {/* 导出统计 */}
          {preview && preview.count > 0 && (
            <div className="export-stats">
              <div className="export-stat">
                <span className="export-stat-value">{preview.count}</span>
                <span className="export-stat-label">卡片总数</span>
              </div>
              <div className="export-stat">
                <span className="export-stat-value">{getScopeLabel()}</span>
                <span className="export-stat-label">导出范围</span>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

type ScopeOptionProps = {
  label: string
  checked: boolean
  onChange: () => void
  disabled?: boolean
  children?: React.ReactNode
}

function ScopeOption({ label, checked, onChange, disabled, children }: ScopeOptionProps) {
  return (
    <label className={`export-scope-option ${disabled ? 'disabled' : ''}`}>
      <input
        type="radio"
        name="export-scope"
        checked={checked}
        onChange={onChange}
        disabled={disabled}
      />
      <span className="export-scope-label">{label}</span>
      {children && <div className="export-scope-extra">{children}</div>}
    </label>
  )
}
