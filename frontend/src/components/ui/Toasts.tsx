import { AlertCircle, CheckCircle2, Info, X } from 'lucide-react'
import { useToastStore } from '@/stores/toastStore'

const TONES = {
  info: { box: 'border-border', icon: 'text-accent', Icon: Info },
  pos: { box: 'border-pos/30', icon: 'text-pos', Icon: CheckCircle2 },
  neg: { box: 'border-neg/30', icon: 'text-neg', Icon: AlertCircle },
}

/** Avisos apilados abajo a la derecha (en teléfono, a todo lo ancho); uno por
 *  operación, se cierran solos. El texto va en tinta: el tono lo da el ícono. */
export function Toasts() {
  const toasts = useToastStore((state) => state.toasts)
  const dismiss = useToastStore((state) => state.dismiss)
  if (toasts.length === 0) return null
  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed inset-x-4 bottom-20 z-[60] flex flex-col items-end gap-2 sm:inset-x-auto sm:right-6 lg:bottom-6"
    >
      {toasts.map((toast) => {
        const tone = TONES[toast.tone]
        return (
          <div
            key={toast.id}
            role="status"
            className={`fin-rise pointer-events-auto flex w-full max-w-sm items-start gap-2.5 rounded-panel border bg-surface py-3 pl-3.5 pr-2 text-sm text-ink shadow-float ${tone.box}`}
          >
            <tone.Icon className={`mt-0.5 h-4 w-4 shrink-0 ${tone.icon}`} aria-hidden />
            <span className="flex-1">{toast.message}</span>
            <button
              type="button"
              onClick={() => dismiss(toast.id)}
              className="-my-1 rounded p-1 text-muted hover:bg-surface-2 hover:text-ink"
              aria-label="Cerrar aviso"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )
      })}
    </div>
  )
}
