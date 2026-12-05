import { useEffect, useRef } from 'react'
import { Sparkles } from 'lucide-react'
import { Button } from '@/components/ui/Button'
import { Modal } from '@/components/ui/Modal'
import { formatDate } from '@/lib/format'
import type { ReleaseGroup } from '@/types/api'
import { useMarkReleasesSeen, useReleases, useWhatsNewStore } from './useReleases'

function GroupList({ groups }: { groups: ReleaseGroup[] }) {
  return (
    <div className="space-y-5">
      {groups.map((group) => (
        <section key={group.fecha}>
          <h3 className="figures mb-2 flex items-center gap-2 text-xs font-medium uppercase tracking-wide text-muted">
            {formatDate(group.fecha)}
            {group.unseen ? (
              <span className="rounded-full bg-accent-soft px-1.5 py-0.5 text-[10px] normal-case tracking-normal text-accent">
                Nuevo
              </span>
            ) : null}
          </h3>
          <div className="space-y-3">
            {group.notas.map((nota) => (
              <article key={nota.id} className="panel p-4">
                <div className="mb-1.5 flex flex-wrap items-baseline justify-between gap-x-3">
                  <h4 className="text-sm font-semibold text-ink">{nota.titulo}</h4>
                  <span className="text-xs text-muted">{nota.modulo}</span>
                </div>
                <ul className="list-disc space-y-1 pl-5 text-sm text-ink/90">
                  {nota.cambios.map((cambio, index) => (
                    <li key={index}>{cambio}</li>
                  ))}
                </ul>
              </article>
            ))}
          </div>
        </section>
      ))}
    </div>
  )
}

/**
 * Novedades: el panel con todas las notas y el aviso automático la primera vez que hay algo sin ver.
 * Va montado una sola vez en el armazón de la app; se abre desde el pie y el menú de usuario con
 * `useWhatsNewStore().open()`. Al cerrarse marca como visto lo publicado hasta hoy.
 */
export function WhatsNewMount() {
  const { data } = useReleases()
  const markSeen = useMarkReleasesSeen()
  const mode = useWhatsNewStore((state) => state.mode)
  const open = useWhatsNewStore((state) => state.open)
  const close = useWhatsNewStore((state) => state.close)
  const autoShown = useRef(false)

  const unseen = data?.unseen_count ?? 0

  // Una sola vez por sesión de la app: si hay algo sin ver, se enseña solo.
  useEffect(() => {
    if (!autoShown.current && unseen > 0) {
      autoShown.current = true
      open('auto')
    }
  }, [unseen, open])

  const handleClose = () => {
    close()
    if (unseen > 0 && !markSeen.isPending) markSeen.mutate()
  }

  const groups = mode === 'auto' ? (data?.items ?? []).filter((group) => group.unseen) : (data?.items ?? [])

  return (
    <Modal
      title={mode === 'auto' ? 'Lo nuevo en Atlas Financials' : 'Novedades'}
      open={mode !== null}
      onClose={handleClose}
      size="lg"
    >
      {groups.length > 0 ? (
        <div className="max-h-[60vh] overflow-y-auto pr-1">
          <GroupList groups={groups} />
        </div>
      ) : (
        <div className="py-6 text-center">
          <Sparkles className="mx-auto mb-2 h-6 w-6 text-muted" aria-hidden />
          <p className="text-sm text-muted">Aún no hay novedades publicadas. Aquí verán cada cambio que hagamos.</p>
        </div>
      )}
      <div className="mt-5 flex justify-end gap-2">
        {mode === 'auto' && (data?.total ?? 0) > groups.reduce((sum, group) => sum + group.notas.length, 0) ? (
          <Button variant="ghost" onClick={() => open('all')}>
            Ver todas
          </Button>
        ) : null}
        <Button onClick={handleClose}>Entendido</Button>
      </div>
    </Modal>
  )
}
