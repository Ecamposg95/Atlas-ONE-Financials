import { useEffect } from 'react'
import type { ReactNode } from 'react'
import { useDialogStore } from '@/stores/dialogStore'

interface Props {
  title: string
  open: boolean
  onClose: () => void
  children: ReactNode
  size?: 'sm' | 'md' | 'lg'
  /** Encima de otros modales: una confirmación que se abre desde un modal. */
  layer?: 'top'
}

export function Modal({ title, open, onClose, children, size = 'md', layer }: Props) {
  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      // Con una confirmación abierta encima, Esc es sólo para ella.
      if (event.key === 'Escape' && (layer === 'top' || !useDialogStore.getState().current)) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose, layer])

  if (!open) return null
  return (
    <div className={`fixed inset-0 ${layer === 'top' ? 'z-[58]' : 'z-50'} flex items-start justify-center overflow-y-auto overscroll-contain bg-black/45 p-4 pt-[8vh]`} onMouseDown={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={`w-full ${size === 'lg' ? 'max-w-3xl' : size === 'sm' ? 'max-w-md' : 'max-w-lg'} rounded-xl bg-surface p-6 shadow-float`}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="mb-4 flex items-center justify-between">
          <h2 className="font-display text-lg font-semibold">{title}</h2>
          <button type="button" onClick={onClose} aria-label="Cerrar" className="rounded p-1 text-muted hover:bg-surface-2 hover:text-ink">
            ✕
          </button>
        </div>
        {children}
      </div>
    </div>
  )
}
