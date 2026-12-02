import '@testing-library/jest-dom/vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { AnalysisViewer } from './AnalysisViewer'
import { ContentViewer } from './ContentViewer'
import { fixtureAnalysis, fixtureLegacyProblem, fixtureMultipart } from '../review/fixtures.test-support'
import { legacyAnalysis, legacyContent, parseAnalysisPayload } from './model'

afterEach(cleanup)

describe('shared read-only renderers', () => {
  it('parses analysis JSON before rendering and supports legacy string/object fields', () => {
    const analysis = legacyAnalysis(fixtureLegacyProblem())
    const { container } = render(<AnalysisViewer analysis={analysis} />)
    expect(screen.getByText('原答案')).toBeInTheDocument()
    expect(screen.getByText('原步骤')).toBeInTheDocument()
    expect(container.textContent).not.toContain('compat_root')
    expect(container.textContent).not.toContain('"answer"')
  })
  it('renders canonical small questions by stable ID despite reversed order and duplicate numbers', () => {
    const problem = fixtureMultipart()
    const { container } = render(<AnalysisViewer analysis={problem.analysis} parts={problem.content?.parts} />)
    const a = container.querySelector('[data-part-id="part-a"]') as HTMLElement
    const b = container.querySelector('[data-part-id="part-b"]') as HTMLElement
    expect(within(a).getByText('A')).toBeInTheDocument()
    expect(within(b).getByText('B')).toBeInTheDocument()
  })
  it('shows a missing canonical part instead of borrowing an answer at the same position', () => {
    const problem = fixtureMultipart()
    render(<AnalysisViewer analysis={{ ...problem.analysis!, parts: [problem.analysis!.parts![0]] }} parts={problem.content?.parts} />)
    expect(screen.getByText('暂无该小问解析')).toBeInTheDocument()
  })
  it('supports string steps, thinking, difficulty and mistakes without JSON or crashes', () => {
    render(<AnalysisViewer analysis={fixtureAnalysis({ steps: ['文本步骤'], thinking: '文本思路', difficulty: '简单', mistakes: ['文本错误'] })} />)
    expect(screen.getByText('文本步骤')).toBeInTheDocument()
    expect(screen.getByText('文本思路')).toBeInTheDocument()
    expect(screen.getByText('简单')).toBeInTheDocument()
    expect(screen.getByText('文本错误')).toBeInTheDocument()
  })
  it('rejects malformed or non-object analysis without treating raw JSON as formulas', () => {
    expect(parseAnalysisPayload('{"answer":')).toBeNull()
    expect(parseAnalysisPayload('[]')).toBeNull()
    expect(parseAnalysisPayload('"hello"')).toBeNull()
    expect(parseAnalysisPayload({ steps: [false, 3, { content: 'valid' }] })?.steps).toHaveLength(1)
  })
  it('renders structured English title, letter and options once and preserves blanks', () => {
    const content = fixtureMultipart().content!
    const { container } = render(<ContentViewer content={content} />)
    expect(screen.getAllByText('The Story')).toHaveLength(1)
    expect(screen.getByText('(A)')).toBeInTheDocument()
    expect(screen.getByText('First __1__')).toBeInTheDocument()
    expect(container.querySelector('.katex')).toBeNull()
  })
  it('does not duplicate a legacy single-paragraph English passage as both title and body', () => {
    const content = legacyContent(fixtureLegacyProblem({ subject: 'english', stem_latex: 'Simple passage __21__.' }))
    render(<ContentViewer content={content} />)
    expect(screen.getAllByText('Simple passage __21__.')).toHaveLength(1)
  })
})
