import { useEffect, useRef, useState } from 'react'
import { CalendarDays } from 'lucide-react'

/** Lo que reciben los `onChange` de siempre: `event.target.value` en ISO
 *  (AAAA-MM-DD) o '' si se borró. Así un `<input type="date">` se cambia por
 *  `<DateInput>` sin tocar sus manejadores. */
export interface DateChange {
  target: { value: string }
}

interface Props {
  /** ISO AAAA-MM-DD o ''. */
  value: string
  onChange?: (event: DateChange) => void
  min?: string
  max?: string
  required?: boolean
  disabled?: boolean
  id?: string
  name?: string
  'aria-label'?: string
  'aria-required'?: boolean
  /** Clases del campo de texto (borde, relleno, tamaño). */
  className?: string
  /** Ocupa todo el ancho (formularios); si no, el ancho justo para dd/mm/aaaa. */
  fullWidth?: boolean
}

const PATTERN = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/

/** «2026-12-01» → «01/12/2026». */
export function isoToDisplay(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso)
  return match ? `${match[3]}/${match[2]}/${match[1]}` : ''
}

/** «1/12/2026» → «2026-12-01»; null si no es una fecha real (31/02 no existe). */
export function displayToIso(text: string): string | null {
  const match = PATTERN.exec(text.trim())
  if (!match) return null
  const day = Number(match[1])
  const month = Number(match[2])
  const year = Number(match[3])
  const date = new Date(year, month - 1, day)
  if (date.getFullYear() !== year || date.getMonth() !== month - 1 || date.getDate() !== day) return null
  return `${year}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`
}

/** Pone las diagonales mientras se teclea: «01122026» → «01/12/2026». Respeta
 *  las que escriba el usuario («1/12/2026») y acepta guion o punto. */
export function maskDate(raw: string): string {
  const cleaned = raw.replace(/[^\d/.-]/g, '').replace(/[.-]/g, '/')
  const parts = cleaned.split('/')
  if (parts.length === 1) {
    const digits = parts[0].slice(0, 8)
    return [digits.slice(0, 2), digits.slice(2, 4), digits.slice(4)].filter(Boolean).join('/')
  }
  const day = parts[0].slice(0, 2)
  let month = parts[1]
  let year = parts.slice(2).join('')
  if (month.length > 2) {
    year = month.slice(2) + year
    month = month.slice(0, 2)
  }
  year = year.slice(0, 4)
  return parts.length > 2 || year ? `${day}/${month}/${year}` : `${day}/${month}`
}

/** Fecha en formato de México (dd/mm/aaaa) en cualquier navegador. El
 *  `<input type="date">` nativo muestra «mm/dd/yyyy» si el navegador está en
 *  inglés, y eso en una factura de La Fe es otra fecha. Se teclea o se elige
 *  con el calendario del navegador (botón); el valor sigue siendo ISO. */
export function DateInput({
  value,
  onChange,
  min,
  max,
  required,
  disabled,
  id,
  name,
  className = '',
  fullWidth = false,
  ...aria
}: Props) {
  const [draft, setDraft] = useState(() => isoToDisplay(value))
  const textRef = useRef<HTMLInputElement>(null)
  const nativeRef = useRef<HTMLInputElement>(null)

  // Si el valor cambia desde fuera (otro filtro, un reset), el texto lo sigue.
  useEffect(() => {
    if (displayToIso(draft) !== value) setDraft(isoToDisplay(value))
    // Sólo cuando cambia el valor: mientras se teclea, el borrador manda.
  }, [value])

  // Mensajes de validación en español, con la fecha como la lee el usuario.
  useEffect(() => {
    const input = textRef.current
    if (!input) return
    const iso = displayToIso(draft)
    let message = ''
    if (draft && !iso) message = 'Escribe la fecha como dd/mm/aaaa.'
    else if (iso && min && iso < min) message = `La fecha no puede ser antes del ${isoToDisplay(min)}.`
    else if (iso && max && iso > max) message = `La fecha no puede ser después del ${isoToDisplay(max)}.`
    input.setCustomValidity(message)
  }, [draft, min, max])

  function emit(iso: string) {
    if (iso !== value) onChange?.({ target: { value: iso } })
  }

  function openPicker() {
    const native = nativeRef.current
    if (!native || disabled) return
    try {
      native.showPicker()
    } catch {
      native.focus()
      native.click()
    }
  }

  return (
    <span className={`relative ${fullWidth ? 'block w-full' : 'inline-block'}`}>
      <input
        ref={textRef}
        id={id}
        name={name}
        type="text"
        inputMode="numeric"
        autoComplete="off"
        placeholder="dd/mm/aaaa"
        maxLength={10}
        required={required}
        disabled={disabled}
        value={draft}
        onChange={(event) => {
          const next = maskDate(event.target.value)
          setDraft(next)
          if (!next) emit('')
          else {
            const iso = displayToIso(next)
            if (iso) emit(iso)
          }
        }}
        onBlur={() => {
          // Lo incompleto no se queda a medias: regresa a la última fecha válida.
          if (draft && !displayToIso(draft)) setDraft(isoToDisplay(value))
        }}
        onKeyDown={(event) => {
          if (event.altKey && event.key === 'ArrowDown') {
            event.preventDefault()
            openPicker()
          }
        }}
        className={`figures pr-8 ${fullWidth ? 'w-full' : 'w-[8.75rem]'} ${className}`}
        {...aria}
      />
      <button
        type="button"
        onClick={openPicker}
        disabled={disabled}
        tabIndex={-1}
        aria-label="Abrir calendario"
        title="Elegir en el calendario"
        className="absolute inset-y-0 right-0 flex w-8 items-center justify-center rounded-r text-muted transition-colors hover:text-ink disabled:opacity-50"
      >
        <CalendarDays className="h-4 w-4" aria-hidden />
      </button>
      {/* El calendario nativo: invisible, sólo se abre con el botón. */}
      <input
        ref={nativeRef}
        type="date"
        tabIndex={-1}
        aria-hidden
        value={value}
        min={min}
        max={max}
        disabled={disabled}
        onChange={(event) => {
          setDraft(isoToDisplay(event.target.value))
          emit(event.target.value)
        }}
        className="pointer-events-none absolute bottom-0 right-0 h-px !min-h-0 w-px opacity-0"
      />
    </span>
  )
}
