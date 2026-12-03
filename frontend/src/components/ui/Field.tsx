import { useId } from 'react'
import type { ChangeEvent, InputHTMLAttributes, ReactNode, SelectHTMLAttributes } from 'react'
import { DateInput } from '@/components/ui/DateInput'

const inputClass =
  'w-full rounded border border-border bg-surface px-3 py-2.5 text-sm text-ink transition-colors ' +
  'placeholder:text-muted/60 hover:border-muted/40 disabled:cursor-not-allowed disabled:opacity-60'

interface FieldProps {
  label: string
  required?: boolean
  hint?: string
  /** Control secundario alineado a la derecha de la etiqueta (p. ej. "Mostrar" contraseña). */
  action?: ReactNode
  children: (id: string) => ReactNode
}

export function Field({ label, hint, action, children }: FieldProps) {
  const id = useId()
  return (
    <div className="space-y-1">
      {/* Sin asterisco: la convención es que todo es obligatorio salvo que la etiqueta
          diga "(opcional)". Menos ruido, y aria-required sigue informando al lector de pantalla. */}
      <div className="flex items-baseline justify-between gap-3">
        <label htmlFor={id} className="block text-[11px] font-semibold tracking-wide text-muted">
          {label}
        </label>
        {action}
      </div>
      {children(id)}
      {hint ? <p className="text-xs text-muted/80">{hint}</p> : null}
    </div>
  )
}

export function TextInput({
  label,
  required,
  hint,
  action,
  ...props
}: { label: string; required?: boolean; hint?: string; action?: ReactNode } & InputHTMLAttributes<HTMLInputElement>) {
  if (props.type === 'date') {
    // Fechas en dd/mm/aaaa aunque el navegador esté en inglés (ver DateInput).
    const { value, onChange, min, max, disabled, name } = props
    return (
      <Field label={label} required={required} hint={hint} action={action}>
        {(id) => (
          <DateInput
            id={id}
            name={name}
            fullWidth
            aria-required={required}
            required={required}
            disabled={disabled}
            value={typeof value === 'string' ? value : ''}
            min={typeof min === 'string' ? min : undefined}
            max={typeof max === 'string' ? max : undefined}
            // Los manejadores sólo leen `event.target.value`.
            onChange={onChange ? (event) => onChange(event as ChangeEvent<HTMLInputElement>) : undefined}
            className={inputClass}
          />
        )}
      </Field>
    )
  }
  return (
    <Field label={label} required={required} hint={hint} action={action}>
      {(id) => <input id={id} aria-required={required} required={required} className={inputClass} {...props} />}
    </Field>
  )
}

export function SelectInput({
  label,
  required,
  options,
  placeholder,
  hint,
  ...props
}: {
  label: string
  required?: boolean
  options: { value: string; label: string }[]
  placeholder?: string
  hint?: string
} & SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <Field label={label} required={required} hint={hint}>
      {(id) => (
        <select id={id} aria-required={required} required={required} className={inputClass} {...props}>
          {placeholder !== undefined ? <option value="">{placeholder}</option> : null}
          {options.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      )}
    </Field>
  )
}
