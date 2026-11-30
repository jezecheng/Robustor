/**
 * 提示词（只读）
 *
 * 管理员在左侧边栏进入，按学科下拉选择，查看各使用场景实际调用的提示词。
 */

import { useState } from 'react'
import { Card } from '../ui/Card'
import { usePrompts, usePromptSubjects, type PromptScenario } from '../api/queries/prompts'

function PromptBlock({
  label,
  content,
  variables,
}: {
  label: string
  content: string
  variables?: string[]
}) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap' }}>
        <span style={{ fontSize: 12, fontWeight: 600 }}>{label}</span>
        {variables && variables.length > 0 && (
          <span className="muted" style={{ fontSize: 11 }}>
            变量：{variables.map((name) => `$${name}`).join('、')}
          </span>
        )}
      </div>
      <pre
        style={{
          margin: 0,
          padding: 'var(--space-3)',
          background: 'var(--surface-2)',
          border: '1px solid var(--line)',
          borderRadius: 'var(--radius-sm)',
          fontFamily: 'var(--font-mono)',
          fontSize: 12,
          lineHeight: 1.65,
          color: 'var(--ink-2)',
          whiteSpace: 'pre-wrap',
          wordBreak: 'break-word',
          maxHeight: 360,
          overflow: 'auto',
        }}
      >
        {content}
      </pre>
    </div>
  )
}

function ScenarioCard({ scenario, index }: { scenario: PromptScenario; index: number }) {
  return (
    <Card title={`${index + 1}. ${scenario.name}`} subtitle={scenario.scene}>
      <div className="stack" style={{ gap: 'var(--space-3)' }}>
        <PromptBlock label="System 提示词" content={scenario.system} />
        <PromptBlock label="User 提示词" content={scenario.user} variables={scenario.variables} />
      </div>
    </Card>
  )
}

export default function Prompts() {
  const [subject, setSubject] = useState('math')
  const subjects = usePromptSubjects()
  const options = subjects.data ?? []
  const selected = options.some((item) => item.subject === subject)
    ? subject
    : options[0]?.subject ?? subject
  const prompts = usePrompts(selected)

  return (
    <div className="page">
      <Card
        title="提示词"
        subtitle="只读展示：各学科、各使用场景实际调用的提示词原文及模板变量"
        actions={
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
            <span className="muted" style={{ fontSize: 12 }}>
              学科
            </span>
            <select
              className="input"
              value={selected}
              onChange={(event) => setSubject(event.target.value)}
              style={{ width: 'auto', minWidth: 160 }}
            >
              {options.map((item) => (
                <option key={item.subject} value={item.subject}>
                  {item.label}（{item.scenario_count} 个场景）
                </option>
              ))}
            </select>
            {prompts.data && (
              <span className="chip chip-static" style={{ fontSize: 11 }}>
                版本 {prompts.data.version}
              </span>
            )}
          </div>
        }
      >
        <div className="muted" style={{ fontSize: 12 }}>
          提示词由后端代码维护，此处仅供查看；如需调整请修改代码并发布新版本。
        </div>
      </Card>

      {prompts.isLoading && <Card title="加载中...">正在读取提示词</Card>}

      {prompts.isError && (
        <Card title="无法查看提示词">
          <div style={{ color: 'var(--red)', fontSize: 13 }}>
            {(prompts.error as Error)?.message || '请求失败，请确认当前账号为管理员'}
          </div>
        </Card>
      )}

      {prompts.data && (
        <>
          {prompts.data.global_scenarios.length > 0 && (
            <div className="muted" style={{ fontSize: 12 }}>
              公共提示词（所有学科共用）
            </div>
          )}
          {prompts.data.global_scenarios.map((scenario, index) => (
            <ScenarioCard key={scenario.key} scenario={scenario} index={index} />
          ))}

          <div className="muted" style={{ fontSize: 12 }}>
            学科提示词 · {prompts.data.label}（后续学科请在顶部下拉切换）
          </div>
          {prompts.data.scenarios.map((scenario, index) => (
            <ScenarioCard key={scenario.key} scenario={scenario} index={index} />
          ))}
        </>
      )}
    </div>
  )
}
