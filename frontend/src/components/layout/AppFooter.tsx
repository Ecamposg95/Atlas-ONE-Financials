import { useQuery } from '@tanstack/react-query'
import { api } from '@/api/client'
import { UnseenDot } from '@/features/whats-new/UnseenDot'
import { useUnseenReleases, useWhatsNewStore } from '@/features/whats-new/useReleases'

interface Health {
  status: string
  service: string
  environment: string
  /** CalVer AAAA.MM.DD; "dev" fuera de una imagen. */
  version: string
  git_sha: string | null
}

/** Pie discreto: identidad, versión con enlace a Novedades y —sólo fuera de
 *  producción— el entorno, para no confundir un ambiente de prueba con el real. */
export function AppFooter() {
  const { data } = useQuery({
    queryKey: ['health'],
    queryFn: async () => (await api.get<Health>('/health')).data,
    staleTime: 10 * 60 * 1000,
    retry: false,
  })
  const unseen = useUnseenReleases()
  const openWhatsNew = useWhatsNewStore((state) => state.open)

  return (
    <footer className="shrink-0 border-t border-border bg-surface px-6 py-3 lg:px-10">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-2 text-xs text-muted">
        <span className="truncate">
          <span className="font-semibold text-ink">Atlas ONE Financials</span>
          {/* La bajada completa sólo cuando hay ancho: en móvil desplazaría la versión. */}
          <span className="hidden sm:inline"> · Administración financiera y contable · Atlas Tech</span>
        </span>
        <span className="figures flex shrink-0 items-center gap-3">
          {data?.environment && data.environment !== 'production' ? (
            <span className="rounded bg-warn/15 px-1.5 py-0.5 font-medium uppercase text-warn">
              {data.environment}
            </span>
          ) : null}
          <button
            type="button"
            onClick={() => openWhatsNew()}
            className="flex items-center gap-1.5 rounded px-1 text-muted transition-colors hover:text-ink"
            title="Ver las novedades"
          >
            {unseen > 0 ? <UnseenDot /> : null}
            <span>Novedades</span>
            {unseen > 0 ? <span className="sr-only"> ({unseen} sin leer)</span> : null}
            {data?.version ? (
              <span>
                · v{data.version}
                {data.git_sha ? ` · ${data.git_sha}` : ''}
              </span>
            ) : null}
          </button>
        </span>
      </div>
    </footer>
  )
}
