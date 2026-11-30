import { useRef, useEffect, type InputHTMLAttributes } from 'react'

export type CheckboxProps = Omit<InputHTMLAttributes<HTMLInputElement>, 'onChange' | 'type'> & {
  checked: boolean
  indeterminate?: boolean
  onChange: (checked: boolean) => void
  disabled?: boolean
  label?: string
  className?: string
}

export function Checkbox({
  checked,
  indeterminate = false,
  onChange,
  disabled = false,
  label,
  className = '',
  ...rest
}: CheckboxProps) {
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (inputRef.current) {
      inputRef.current.indeterminate = indeterminate
    }
  }, [indeterminate])

  const handleChange = () => {
    if (!disabled) {
      onChange(!checked)
    }
  }

  return (
    <label className={`checkbox ${disabled ? 'checkbox-disabled' : ''} ${className}`.trim()}>
      <span className="checkbox-box">
        <input
          ref={inputRef}
          type="checkbox"
          className="checkbox-input"
          checked={checked}
          disabled={disabled}
          onChange={handleChange}
          {...rest}
        />
        <span className={`checkbox-icon ${indeterminate ? 'checkbox-indeterminate' : ''}`}>
          {checked && !indeterminate && (
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
              <path d="M2.5 6L5 8.5L9.5 3.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          )}
          {indeterminate && (
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
              <path d="M3 6H9" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          )}
        </span>
      </span>
      {label && <span className="checkbox-label">{label}</span>}
    </label>
  )
}
