import { useState } from 'react'
import type { CSSProperties } from 'react'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { Tag } from '../ui/Tag'
import {
  useAiConfig,
  useCreateAiProvider,
  useDeleteAiProvider,
  usePatchAiProvider,
  useTestAiProvider,
} from '../api/queries/settings'
import type { components } from '../api/types'

type AiProviderOut = components['schemas']['AiProviderOut']
type AiProviderTestOut = components['schemas']['AiProviderTestOut']

const inputStyle: CSSProperties = {
  padding: '6px 10px',
  border: '1px solid var(--line-strong)',
  borderRadius: 'var(--radius-sm)',
  background: 'var(--surface)',
  color: 'var(--ink)',
  fontSize: 13,
}

const KEY_SOURCE_LABEL: Record<string, string> = {
  db: '数据库',
  env: '环境变量',
  none: '未配置',
}

export default function Settings() {
  const config = useAiConfig()
  const createProvider = useCreateAiProvider()
  const patchProvider = usePatchAiProvider()
  const deleteProvider = useDeleteAiProvider()
  const testProvider = useTestAiProvider()

  const [editingId, setEditingId] = useState<string | null>(null)
  const [name, setName] = useState('')
  const [baseUrl, setBaseUrl] = useState('')
  const [model, setModel] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [notice, setNotice] = useState('')
  const [testingId, setTestingId] = useState<string | null>(null)
  const [testResults, setTestResults] = useState<Record<string, AiProviderTestOut>>({})

  const resetForm = () => {
    setEditingId(null)
    setName('')
    setBaseUrl('')
    setModel('')
    setApiKey('')
  }

  const startEdit = (provider: AiProviderOut) => {
    setEditingId(provider.id)
    setName(provider.name)
    setBaseUrl(provider.base_url)
    setModel(provider.model)
    setApiKey('')
    setNotice('')
  }

  const saving = createProvider.isPending || patchProvider.isPending
  const canSave =
    name.trim().length > 0 &&
    baseUrl.trim().length > 0 &&
    model.trim().length > 0 &&
    (editingId !== null || apiKey.trim().length > 0)

  const save = () => {
    if (!canSave || saving) return
    const body = { name: name.trim(), base_url: baseUrl.trim(), model: model.trim() }
    if (editingId) {
      patchProvider.mutate(
        { id: editingId, patch: { ...body, api_key: apiKey.trim() || undefined } },
        {
          onSuccess: () => {
            setNotice(`已更新「${body.name}」，下一个识别任务立即生效。`)
            resetForm()
          },
          onError: () => setNotice('保存失败，请检查 Base URL 与必填项。'),
        },
      )
      return
    }
    createProvider.mutate(
      { ...body, api_key: apiKey.trim() },
      {
        onSuccess: (data) => {
          const active = data.providers?.find((item) => item.is_active)
          setNotice(active ? `已保存「${active.name}」并设为当前使用。` : `已保存「${body.name}」。`)
          resetForm()
        },
        onError: () => setNotice('保存失败，请检查 Base URL 与必填项。'),
      },
    )
  }

  const activate = (provider: AiProviderOut) => {
    if (saving) return
    patchProvider.mutate(
      { id: provider.id, patch: { is_active: true } },
      { onSuccess: () => setNotice(`已切换到「${provider.name}」。`) },
    )
  }

  const test = (provider: AiProviderOut) => {
    if (testingId) return
    setTestingId(provider.id)
    testProvider.mutate(provider.id, {
      onSuccess: (result) => setTestResults((prev) => ({ ...prev, [provider.id]: result })),
      onError: () =>
        setTestResults((prev) => ({
          ...prev,
          [provider.id]: { ok: false, latency_ms: 0, message: '请求失败，请查看服务端日志' },
        })),
      onSettled: () => setTestingId(null),
    })
  }

  const remove = (provider: AiProviderOut) => {
    if (deleteProvider.isPending) return
    if (!window.confirm(`确认删除配置「${provider.name}」？删除后无法恢复。`)) return
    deleteProvider.mutate(provider.id, {
      onSuccess: () => {
        setNotice(`已删除「${provider.name}」。`)
        if (editingId === provider.id) resetForm()
      },
    })
  }

  const data = config.data
  const providers = data?.providers ?? []
  const vlmWithoutKey = data?.effective_provider === 'vlm' && !data.effective_api_key_set

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1 className="page-title">设置</h1>
          <p className="page-desc">AI 配置</p>
        </div>
      </div>

      <div className="stack">
        <Card
          title="AI 配置"
          subtitle="名称、Base URL、模型、Key 作为一个整体保存；只有标注「使用中」的一条参与识别。"
        >
          <div className="stack" style={{ gap: 'var(--space-3)' }}>
            {!providers.length ? (
              <div className="muted">还没有保存配置，可在下方新增；未配置时回落到环境变量。</div>
            ) : (
              providers.map((provider) => (
                <div
                  key={provider.id}
                  className="stack"
                  style={{ paddingBottom: 8, borderBottom: '1px solid var(--line)', gap: 4 }}
                >
                  <div className="row-wrap">
                    <strong style={{ minWidth: 110 }}>{provider.name}</strong>
                    <span
                      className="mono muted"
                      title={provider.base_url}
                      style={{ maxWidth: 300, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                    >
                      {provider.base_url}
                    </span>
                    <Tag>{provider.model}</Tag>
                    {provider.is_active && <Tag>使用中</Tag>}
                    <span className="muted" style={{ fontSize: 12 }}>
                      {provider.has_key ? 'Key 已保存' : '未设置 Key'}
                    </span>
                    <div className="grow" />
                    <Button size="sm" disabled={testingId === provider.id} onClick={() => test(provider)}>
                      {testingId === provider.id ? '测试中…' : '测试'}
                    </Button>
                    <Button size="sm" disabled={saving} onClick={() => startEdit(provider)}>
                      编辑
                    </Button>
                    <Button size="sm" disabled={provider.is_active || saving} onClick={() => activate(provider)}>
                      使用
                    </Button>
                    <Button size="sm" disabled={deleteProvider.isPending} onClick={() => remove(provider)}>
                      删除
                    </Button>
                  </div>
                  {testResults[provider.id] && (
                    <span
                      className="mono"
                      style={{ fontSize: 12, color: testResults[provider.id].ok ? 'var(--ok)' : 'var(--danger)' }}
                    >
                      {testResults[provider.id].ok
                        ? `连接正常 · ${testResults[provider.id].latency_ms}ms · ${testResults[provider.id].message}`
                        : `测试失败 · ${testResults[provider.id].message}`}
                    </span>
                  )}
                </div>
              ))
            )}
            {notice && <span className="mono" style={{ color: 'var(--ok)' }}>{notice}</span>}
          </div>
        </Card>

        <Card
          title={editingId ? `编辑配置${name ? `：${name}` : ''}` : '新增配置'}
          subtitle="保存后 Key 不再显示、无法查看；更换需重新填写覆盖。"
        >
          <div className="stack" style={{ gap: 'var(--space-3)' }}>
            <label className="stack" style={{ gap: 4 }}>
              <span className="muted">名称</span>
              <input value={name} onChange={(event) => setName(event.target.value)} placeholder="例如 主力模型 / 备用 Key" style={{ ...inputStyle, maxWidth: 320 }} />
            </label>
            <label className="stack" style={{ gap: 4 }}>
              <span className="muted">Base URL（完整 chat/completions 端点）</span>
              <input value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} placeholder="https://api.openai.com/v1/chat/completions" style={inputStyle} />
            </label>
            <label className="stack" style={{ gap: 4 }}>
              <span className="muted">模型</span>
              <input value={model} onChange={(event) => setModel(event.target.value)} placeholder="gpt-4o-mini" style={{ ...inputStyle, maxWidth: 320 }} />
            </label>
            <label className="stack" style={{ gap: 4 }}>
              <span className="muted">API Key</span>
              <input
                type="password"
                value={apiKey}
                onChange={(event) => setApiKey(event.target.value)}
                autoComplete="new-password"
                placeholder={editingId ? '已保存，留空则不修改' : '粘贴 API Key'}
                style={inputStyle}
              />
            </label>
            <div className="row-wrap">
              <Button variant="primary" onClick={save} disabled={!canSave || saving}>
                {saving ? '保存中…' : editingId ? '保存修改' : '保存配置'}
              </Button>
              {editingId && <Button onClick={resetForm} disabled={saving}>取消</Button>}
            </div>
          </div>
        </Card>

        <Card title="实际生效" subtitle="优先级：数据库保存值 > 环境变量 > 默认值。">
          <div className="stack" style={{ gap: 'var(--space-2)' }}>
            <div className="row-wrap"><span className="muted" style={{ width: 96 }}>provider</span><span className="mono">{data?.effective_provider ?? '—'}</span></div>
            <div className="row-wrap"><span className="muted" style={{ width: 96 }}>Base URL</span><span className="mono">{data?.effective_base_url ?? '—'}</span></div>
            <div className="row-wrap"><span className="muted" style={{ width: 96 }}>模型</span><span className="mono">{data?.effective_model ?? '—'}</span></div>
            <div className="row-wrap">
              <span className="muted" style={{ width: 96 }}>API Key</span>
              <span className="mono">
                {data?.effective_api_key_set
                  ? `已配置（来源：${KEY_SOURCE_LABEL[data.api_key_source] ?? data.api_key_source}）`
                  : '未配置'}
              </span>
            </div>
            {vlmWithoutKey && (
              <div className="muted" style={{ color: 'var(--danger)', fontSize: 12 }}>
                provider 为 vlm 但没有可用 Key，识别会自动回落到 mock。
              </div>
            )}
          </div>
        </Card>
      </div>
    </div>
  )
}
