import type { ContentPartOut, ProblemContentOut } from '../../api/queries/workflow'
import { StemRenderer } from '../common/StemRenderer'
import Latex from '../common/Latex'
import { partTitle } from './model'
import './exam.css'

function Options({ options, textMode }: { options?: string[]; textMode?: 'latex' | 'plain' }) {
  if (!options?.length) return null
  return <ul className="exam-options">{options.map((option, index) => <li key={index}><Latex value={option} mixed textMode={textMode} /></li>)}</ul>
}

export function ContentPartViewer({ part, index, textMode }: { part: ContentPartOut; index: number; textMode?: 'latex' | 'plain' }) {
  return <section className="exam-part" data-part-id={part.part_id}>
    <h4>{partTitle(part, index)}</h4>
    {part.title && <h5><Latex value={part.title} mixed textMode={textMode} /></h5>}
    {part.stem && <StemRenderer content={part.stem} showType={false} parseHeader={false} textMode={textMode} />}
    <Options options={part.options} textMode={textMode} />
  </section>
}

export function ContentViewer({ content, section, includeParts = true }: { content: ProblemContentOut; section?: string; includeParts?: boolean }) {
  return <div className="exam-content">
    {content.letter && <div className="muted">({content.letter})</div>}
    {content.title && <h3 className="exam-content-title"><Latex value={content.title} mixed textMode={content.text_mode} /></h3>}
    {content.stem ? <StemRenderer content={content.stem} section={section} parseHeader={false} textMode={content.text_mode} /> : <span className="muted">（空题干）</span>}
    <Options options={content.options} textMode={content.text_mode} />
    {includeParts && content.parts?.map((part, index) => <ContentPartViewer key={part.part_id} part={part} index={index} textMode={content.text_mode} />)}
  </div>
}
