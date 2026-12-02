import type { ReactNode } from 'react'
import type { AnalysisFieldsOut, AnalysisPayloadOut, ContentPartOut } from '../../api/queries/workflow'
import Latex from '../common/Latex'
import { FieldProvenance } from './FieldProvenance'
import type { FieldMetadata } from './locks'
import { analysisPath } from './locks'
import { contentParts, partTitle } from './model'
import './exam.css'

export function AnalysisBlock({ title, path, meta, children }: { title: string; path: string; meta?: FieldMetadata; children: ReactNode }) {
  return <section className="exam-analysis-block">
    <div className="exam-block-head"><h4>{title}</h4>{meta && <FieldProvenance meta={meta} path={path} />}</div>
    <div>{children}</div>
  </section>
}

function Chips({ items }: { items?: string[] }) {
  return <div className="exam-chips">{items?.map((item, index) => <span key={index} className="chip chip-static"><Latex value={item} mixed inline /></span>)}</div>
}

export function AnalysisFieldsViewer({ fields, meta, partId }: { fields: AnalysisFieldsOut; meta?: FieldMetadata; partId?: string }) {
  const path = (field: string) => analysisPath(field, partId)
  const thinking = fields.thinking
  const difficulty = fields.difficulty
  return <div className="exam-analysis">
    {fields.answer && <AnalysisBlock title="答案" path={path('answer')} meta={meta}><Latex value={fields.answer} mixed block /></AnalysisBlock>}
    {!!fields.steps?.length && <AnalysisBlock title="解题步骤" path={path('steps')} meta={meta}>
      <ol className="exam-step-list">{fields.steps.map((step, index) => <li key={index}>
        <Latex value={typeof step === 'string' ? step : step.content} mixed />
        {typeof step !== 'string' && step.reason && <div className="muted">依据：<Latex value={step.reason} mixed inline /></div>}
      </li>)}</ol>
    </AnalysisBlock>}
    {thinking && <AnalysisBlock title="解题思路" path={path('thinking')} meta={meta}>
      {typeof thinking === 'string' ? <Latex value={thinking} mixed /> : <div className="exam-thinking">
        {thinking.problem_type && <div><span className="muted">题型：</span><Latex value={thinking.problem_type} mixed inline /></div>}
        {thinking.method && <div><span className="muted">方法：</span><Latex value={thinking.method} mixed inline /></div>}
        {thinking.breakthrough && <div><span className="muted">突破点：</span><Latex value={thinking.breakthrough} mixed inline /></div>}
        <Chips items={thinking.key_conditions} />
      </div>}
    </AnalysisBlock>}
    {!!fields.knowledge?.direct?.length && <AnalysisBlock title="直接知识点" path={path('knowledge.direct')} meta={meta}><Chips items={fields.knowledge.direct} /></AnalysisBlock>}
    {!!fields.knowledge?.prerequisites?.length && <AnalysisBlock title="前置知识" path={path('knowledge.prerequisites')} meta={meta}><Chips items={fields.knowledge.prerequisites} /></AnalysisBlock>}
    {!!fields.methods?.length && <AnalysisBlock title="方法" path={path('methods')} meta={meta}><Chips items={fields.methods} /></AnalysisBlock>}
    {!!fields.mistakes?.length && <AnalysisBlock title="易错点" path={path('mistakes')} meta={meta}>
      <ul className="exam-step-list">{fields.mistakes.map((mistake, index) => <li key={index}>
        <Latex value={typeof mistake === 'string' ? mistake : mistake.error} mixed />
        {typeof mistake !== 'string' && mistake.reason && <div className="muted">原因：<Latex value={mistake.reason} mixed inline /></div>}
      </li>)}</ul>
    </AnalysisBlock>}
    {difficulty && <AnalysisBlock title="难度" path={path('difficulty')} meta={meta}>
      {typeof difficulty === 'string' ? <Latex value={difficulty} mixed /> : <>
        <span className="chip chip-static">{({ easy: '简单', medium: '中等', hard: '困难' }[difficulty.level] ?? difficulty.level) || '未标注'}</span>
        {difficulty.reason && <div className="muted"><Latex value={difficulty.reason} mixed /></div>}
      </>}
    </AnalysisBlock>}
    {fields.confidence != null && <div className="exam-provenance">信心指数 {Math.round(fields.confidence * 100)}%{fields.confidence < .7 && ' · 建议人工复核（不阻止发布）'}</div>}
  </div>
}

export type AnalysisViewerProps = {
  analysis?: AnalysisPayloadOut | null
  parts?: ContentPartOut[]
  meta?: FieldMetadata
  includeParts?: boolean
}

export function AnalysisViewer({ analysis, parts, meta, includeParts = true }: AnalysisViewerProps) {
  if (!analysis) return <div className="muted">暂无结构化解析</div>
  // Never match canonical small questions by printed number or array position.
  const ordered = parts?.length
    ? contentParts({ parts }).map((part, index) => ({ id: part.part_id, title: partTitle(part, index), value: analysis.parts?.find((item) => item.part_id === part.part_id) }))
    : (analysis.parts ?? []).map((part, index) => ({ id: part.part_id, title: part.number ? `小问 ${part.number}` : `小问 ${index + 1}`, value: part }))
  return <div className="exam-analysis">
    <AnalysisFieldsViewer fields={analysis} meta={meta} />
    {includeParts && ordered.map((part) => <section key={part.id} className="exam-part" data-part-id={part.id}>
      <h4>{part.title} · 解析</h4>
      {part.value ? <AnalysisFieldsViewer fields={part.value} meta={meta} partId={part.id} /> : <span className="muted">暂无该小问解析</span>}
    </section>)}
  </div>
}
