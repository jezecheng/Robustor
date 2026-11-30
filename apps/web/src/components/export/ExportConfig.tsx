import { Checkbox } from '../../ui/Checkbox'

export type ExportConfigValue = {
  front: ('stem' | 'images')[]
  back: ('answer' | 'wrong' | 'knowledge' | 'steps')[]
  groupBy: 'subject' | 'knowledge' | 'document'
  includeTags: boolean
}

export type ExportConfigProps = {
  value: ExportConfigValue
  onChange: (value: ExportConfigValue) => void
  className?: string
}

type FieldOption = {
  key: string
  label: string
}

const FRONT_OPTIONS: FieldOption[] = [
  { key: 'stem', label: '题干' },
  { key: 'images', label: '题目图片' },
]

const BACK_OPTIONS: FieldOption[] = [
  { key: 'answer', label: '正确答案' },
  { key: 'wrong', label: '我的错解' },
  { key: 'knowledge', label: '知识点' },
  { key: 'steps', label: '解题步骤' },
]

const GROUP_OPTIONS: { key: ExportConfigValue['groupBy']; label: string }[] = [
  { key: 'subject', label: '按科目' },
  { key: 'knowledge', label: '按知识点' },
  { key: 'document', label: '按试卷' },
]

export function ExportConfig({ value, onChange, className = '' }: ExportConfigProps) {
  const toggleFront = (key: 'stem' | 'images') => {
    const front = value.front.includes(key)
      ? value.front.filter(k => k !== key)
      : [...value.front, key]
    onChange({ ...value, front })
  }

  const toggleBack = (key: 'answer' | 'wrong' | 'knowledge' | 'steps') => {
    const back = value.back.includes(key)
      ? value.back.filter(k => k !== key)
      : [...value.back, key]
    onChange({ ...value, back })
  }

  const setGroupBy = (groupBy: ExportConfigValue['groupBy']) => {
    onChange({ ...value, groupBy })
  }

  const toggleTags = () => {
    onChange({ ...value, includeTags: !value.includeTags })
  }

  return (
    <div className={`export-config ${className}`.trim()}>
      <div className="export-config-section">
        <div className="export-config-title">正面内容</div>
        <div className="export-config-options">
          {FRONT_OPTIONS.map(opt => (
            <Checkbox
              key={opt.key}
              checked={value.front.includes(opt.key as 'stem' | 'images')}
              onChange={() => toggleFront(opt.key as 'stem' | 'images')}
              label={opt.label}
            />
          ))}
        </div>
      </div>

      <div className="export-config-section">
        <div className="export-config-title">背面内容</div>
        <div className="export-config-options">
          {BACK_OPTIONS.map(opt => (
            <Checkbox
              key={opt.key}
              checked={value.back.includes(opt.key as 'answer' | 'wrong' | 'knowledge' | 'steps')}
              onChange={() => toggleBack(opt.key as 'answer' | 'wrong' | 'knowledge' | 'steps')}
              label={opt.label}
            />
          ))}
        </div>
      </div>

      <div className="export-config-section">
        <div className="export-config-title">卡片分组</div>
        <div className="export-config-options export-config-radio-group">
          {GROUP_OPTIONS.map(opt => (
            <label key={opt.key} className="export-config-radio">
              <input
                type="radio"
                name="groupBy"
                checked={value.groupBy === opt.key}
                onChange={() => setGroupBy(opt.key)}
              />
              <span>{opt.label}</span>
            </label>
          ))}
        </div>
      </div>

      <div className="export-config-section">
        <div className="export-config-title">附加设置</div>
        <div className="export-config-options">
          <Checkbox
            checked={value.includeTags}
            onChange={toggleTags}
            label="自动添加知识点为 Anki 标签"
          />
        </div>
      </div>
    </div>
  )
}
