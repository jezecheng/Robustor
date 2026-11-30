import { Latex } from '../common/Latex'

export type CardPreviewProps = {
  front: {
    stem: string
    images?: string[]
    subject?: string
    tags?: string[]
  }
  back: {
    answer?: string
    wrong?: string
    knowledge?: string[]
  }
  className?: string
}

export function CardPreview({ front, back, className = '' }: CardPreviewProps) {
  return (
    <div className={`card-preview ${className}`.trim()}>
      <div className="card-preview-front">
        <div className="card-preview-header">
          <span className="card-preview-label">正面</span>
          {front.subject && <span className="card-preview-subject">{front.subject}</span>}
        </div>
        <div className="card-preview-content">
          {front.tags && front.tags.length > 0 && (
            <div className="card-preview-tags">
              {front.tags.map((tag, i) => (
                <span key={i} className="card-preview-tag">{tag}</span>
              ))}
            </div>
          )}
          <div className="card-preview-stem">
            <Latex value={front.stem} mixed />
          </div>
          {front.images && front.images.length > 0 && (
            <div className="card-preview-images">
              {front.images.map((url, i) => (
                <img key={i} src={url} alt={`题目图片 ${i + 1}`} className="card-preview-image" />
              ))}
            </div>
          )}
        </div>
      </div>
      <div className="card-preview-arrow">→</div>
      <div className="card-preview-back">
        <div className="card-preview-header">
          <span className="card-preview-label">背面</span>
        </div>
        <div className="card-preview-content">
          {back.answer && (
            <div className="card-preview-section">
              <div className="card-preview-section-title">✅ 正确答案</div>
              <div className="card-preview-section-body">
                <Latex value={back.answer} mixed />
              </div>
            </div>
          )}
          {back.wrong && (
            <div className="card-preview-section">
              <div className="card-preview-section-title">❌ 我的错解</div>
              <div className="card-preview-section-body">
                <Latex value={back.wrong} mixed />
              </div>
            </div>
          )}
          {back.knowledge && back.knowledge.length > 0 && (
            <div className="card-preview-section">
              <div className="card-preview-section-title">📚 相关知识点</div>
              <ul className="card-preview-knowledge">
                {back.knowledge.map((kp, i) => (
                  <li key={i}>{kp}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
