import { useEffect, useId, useRef, useState } from 'react'
import { Button } from '@/components/ui/Button'
import { Modal } from '@/components/ui/Modal'
import { useDialogStore } from '@/stores/dialogStore'

/** Anfitrión único de `confirmDialog` y `promptDialog`: vive en el armazón y
 *  pinta la petición en curso con el modal de la app. */
export function Dialogs() {
  const current = useDialogStore((state) => state.current)
  const settle = useDialogStore((state) => state.settle)
  const [text, setText] = useState('')
  const [touched, setTouched] = useState(false)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const confirmRef = useRef<HTMLButtonElement>(null)
  const inputId = useId()

  useEffect(() => {
    setText('')
    setTouched(false)
    if (!current) return
    // El foco va a donde se contesta: el campo del motivo o el botón de aceptar.
    const timer = window.setTimeout(() => {
      if (current.kind === 'prompt') inputRef.current?.focus()
      else confirmRef.current?.focus()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [current])

  if (!current) return null

  const minLength = current.kind === 'prompt' ? (current.minLength ?? 1) : 0
  const tooShort = current.kind === 'prompt' && text.trim().length < minLength
  const cancel = () => settle(current.kind === 'prompt' ? null : false)
  const accept = () => {
    if (current.kind === 'prompt') {
      setTouched(true)
      if (tooShort) {
        inputRef.current?.focus()
        return
      }
      settle(text.trim())
    } else {
      settle(true)
    }
  }

  return (
    <Modal title={current.title} open onClose={cancel} size="sm" layer="top">
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault()
          accept()
        }}
      >
        {current.message ? <p className="text-sm text-ink-soft">{current.message}</p> : null}
        {current.kind === 'prompt' ? (
          <div className="space-y-1">
            <label htmlFor={inputId} className="block text-[11px] font-semibold tracking-wide text-muted">
              {current.inputLabel ?? 'Motivo'}
            </label>
            <textarea
              id={inputId}
              ref={inputRef}
              rows={3}
              maxLength={current.maxLength ?? 500}
              value={text}
              placeholder={current.placeholder}
              aria-required={minLength > 0}
              aria-invalid={touched && tooShort}
              aria-describedby={touched && tooShort ? `${inputId}-error` : undefined}
              onChange={(event) => setText(event.target.value)}
              onKeyDown={(event) => {
                // Enter envía; Shift+Enter hace salto de línea.
                if (event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault()
                  accept()
                }
              }}
              className="w-full resize-none rounded border border-border bg-surface px-3 py-2.5 text-sm text-ink transition-colors placeholder:text-muted/60 hover:border-muted/40"
            />
            {touched && tooShort ? (
              <p id={`${inputId}-error`} className="text-xs text-neg">
                {minLength > 1
                  ? `Escribe el motivo (al menos ${minLength} letras): queda en el historial.`
                  : 'Escribe el motivo: queda en el historial.'}
              </p>
            ) : null}
          </div>
        ) : null}
        <div className="flex flex-wrap justify-end gap-2">
          <Button variant="ghost" onClick={cancel}>
            {current.cancelLabel ?? 'Regresar'}
          </Button>
          <Button
            ref={confirmRef}
            type="submit"
            variant={current.danger ? 'danger' : 'primary'}
          >
            {current.confirmLabel ?? 'Aceptar'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}
