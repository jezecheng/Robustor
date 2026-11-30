// 学科常量：新增学科时，先在后端注册提示词，再在这里补一行。
// SUBJECT_OPTIONS 决定上传/筛选/导出里可选的学科；SUBJECT_LABELS 只负责展示。

export type SubjectOption = { value: string; label: string }

export const SUBJECT_OPTIONS: SubjectOption[] = [
  { value: 'math', label: '数学' },
  { value: 'physics', label: '物理' },
  { value: 'english', label: '英语' },
]

export const SUBJECT_LABELS: Record<string, string> = {
  math: '数学',
  chinese: '语文',
  english: '英语',
  physics: '物理',
  chemistry: '化学',
  biology: '生物',
  history: '历史',
  geography: '地理',
  politics: '政治',
  morality: '道德与法治',
  science: '科学',
}

export const SUBJECT_ORDER = SUBJECT_OPTIONS.map((item) => item.value)

export function subjectLabel(subject: string | null | undefined): string {
  if (!subject) return '未分类'
  return SUBJECT_LABELS[subject] ?? subject
}
