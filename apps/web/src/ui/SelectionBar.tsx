import { Checkbox } from './Checkbox'
import { Button } from './Button'

export type SelectionBarAction = {
  label: string
  icon?: string
  onClick: () => void
  variant?: 'primary' | 'secondary' | 'danger'
  disabled?: boolean
}

export type SelectionBarProps = {
  selectedCount: number
  totalCount: number
  onSelectAll: () => void
  onClearSelection: () => void
  actions: SelectionBarAction[]
  className?: string
}

export function SelectionBar({
  selectedCount,
  totalCount,
  onSelectAll,
  onClearSelection,
  actions,
  className = '',
}: SelectionBarProps) {
  const isAllSelected = selectedCount === totalCount && totalCount > 0
  const isIndeterminate = selectedCount > 0 && selectedCount < totalCount
  const hasSelection = selectedCount > 0

  const handleCheckboxChange = () => {
    if (isAllSelected || isIndeterminate) {
      onClearSelection()
    } else {
      onSelectAll()
    }
  }

  return (
    <div className={`selection-bar ${className}`.trim()}>
      <div className="selection-bar-left">
        <Checkbox
          checked={isAllSelected}
          indeterminate={isIndeterminate}
          onChange={handleCheckboxChange}
          label="全选"
        />
        <span className="selection-bar-count">
          已选 <strong>{selectedCount}</strong> / {totalCount} 项
        </span>
      </div>
      <div className="selection-bar-actions">
        {actions.map((action, index) => (
          <Button
            key={index}
            variant={action.variant || 'secondary'}
            size="sm"
            onClick={action.onClick}
            disabled={action.disabled || !hasSelection}
          >
            {action.label}
          </Button>
        ))}
      </div>
    </div>
  )
}
