import { useState } from 'react'
import { CalendarClock, X } from 'lucide-react'
import { useNotices } from './useReleases'

const DISMISSED_KEY = 'financials.avisos.cerrados'

function readDismissed(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(DISMISSED_KEY) ?? '[]')
    return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
  } catch {
    return []
  }
}

/** Lista 4 · 12: banda delgada con los avisos previos vigentes. Cada uno se cierra y se recuerda en el navegador. */
export function NoticeBanner() {
  const { data } = useNotices()
  const [dismissed, setDismissed] = useState<string[]>(readDismissed)
  const notices = data?.items ?? []
  const visible = notices.filter((notice) => !dismissed.includes(notice.id))
  if (!visible.length) return null

  function dismiss(id: string) {
    // Sólo se guardan los que siguen vigentes: la lista no crece para siempre.
    const current = new Set(notices.map((notice) => notice.id))
    const next = [...dismissed.filter((item) => current.has(item)), id]
    setDismissed(next)
    try {
      localStorage.setItem(DISMISSED_KEY, JSON.stringify(next))
    } catch {
      // Sin almacenamiento (modo privado): se cierra sólo en esta sesión.
    }
  }

  return (
    <div className="shrink-0 border-b border-warn/40 bg-warn/10">
      {visible.map((notice) => (
        <div key={notice.id} role="status" className="flex items-start gap-2.5 px-4 py-2 text-sm sm:px-6 lg:px-8">
          <CalendarClock className="mt-0.5 h-4 w-4 shrink-0 text-warn" aria-hidden />
          <p className="min-w-0 flex-1 text-ink">
            <span className="font-semibold">{notice.titulo}.</span>{' '}
            <span className="text-ink/85">{notice.mensaje}</span>
          </p>
          <button
            type="button"
            onClick={() => dismiss(notice.id)}
            aria-label={`Cerrar aviso: ${notice.titulo}`}
            className="rounded p-0.5 text-muted hover:bg-warn/10 hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      ))}
    </div>
  )
}
