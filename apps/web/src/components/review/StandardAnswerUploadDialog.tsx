import { useState, useRef } from 'react'
import type { StandardAnswerResultOut, WorkflowDocumentOut } from '../../api/queries/workflow'
import { Button } from '../../ui/Button'
import { WorkbenchDialog } from './WorkbenchDialog'

export type StandardAnswerUploadDialogProps = {
  document: WorkflowDocumentOut
  pending: boolean
  error?: string
  onClose: () => void
  onUpload: (file: File) => void
}

export function StandardAnswerUploadDialog({ document, pending, error, onClose, onUpload }: StandardAnswerUploadDialogProps) {
  const [file, setFile] = useState<File | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  const handleSubmit = () => {
    if (file && !pending) {
      onUpload(file)
    }
  }

  return (
    <WorkbenchDialog
      title="上传标准答案"
      busy={pending}
      onClose={onClose}
      footer={<>
        <Button variant="ghost" onClick={onClose} disabled={pending}>取消</Button>
        <Button variant="primary" disabled={!file || pending} onClick={handleSubmit}>
          {pending ? '识别中…' : '上传并识别'}
        </Button>
      </>}
    >
      <div className="wb-field">
        <p>上传标准答案文件（PDF 或图片），系统将自动识别答案并匹配到对应题目。</p>
        <p>匹配成功的答案将自动写入并锁定，后续 AI 生成会跳过已锁定的答案字段。</p>
      </div>
      <label className="wb-field">
        <span>选择答案文件</span>
        <input
          ref={inputRef}
          type="file"
          accept=".pdf,application/pdf,image/png,image/jpeg,image/webp"
          aria-label="选择标准答案文件"
          disabled={pending}
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        />
      </label>
      {file && (
        <div className="wb-hint">
          已选择：{file.name}（{(file.size / 1024).toFixed(1)} KB）
        </div>
      )}
      {error && <div role="alert" className="exam-error">{error}</div>}
    </WorkbenchDialog>
  )
}

export type StandardAnswerResultDialogProps = {
  result: StandardAnswerResultOut
  onClose: () => void
}

export function StandardAnswerResultDialog({ result, onClose }: StandardAnswerResultDialogProps) {
  return (
    <WorkbenchDialog
      title="标准答案匹配结果"
      onClose={onClose}
      footer={<Button variant="primary" onClick={onClose}>确定</Button>}
    >
      <div className="wb-field">
        <p>识别答案：{result.total_recognized} 个</p>
        <p>成功匹配：{result.total_matched} 个</p>
        <p>已锁定：{result.total_locked} 个</p>
        {result.unmatched_count > 0 && (
          <p className="text-warning">未匹配：{result.unmatched_count} 个（题号无法对应）</p>
        )}
      </div>

      {result.matches.length > 0 && (
        <details className="wb-details" open>
          <summary>匹配详情（{result.matches.length} 题）</summary>
          <table className="wb-table">
            <thead>
              <tr>
                <th>答案题号</th>
                <th>匹配题目</th>
                <th>状态</th>
                <th>备注</th>
              </tr>
            </thead>
            <tbody>
              {result.matches.map((match, index) => (
                <tr key={index}>
                  <td>{match.source_number || '-'}</td>
                  <td>{match.problem_number || match.problem_id.slice(0, 8)}</td>
                  <td>{match.locked ? '✓ 已锁定' : match.matched ? '已匹配' : '未匹配'}</td>
                  <td>{match.error || (match.answer ? match.answer.slice(0, 50) + (match.answer.length > 50 ? '…' : '') : '-')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}

      {result.errors.length > 0 && (
        <details className="wb-details">
          <summary className="text-danger">错误信息（{result.errors.length} 条）</summary>
          <ul>
            {result.errors.map((error, index) => (
              <li key={index}>{error}</li>
            ))}
          </ul>
        </details>
      )}
    </WorkbenchDialog>
  )
}
