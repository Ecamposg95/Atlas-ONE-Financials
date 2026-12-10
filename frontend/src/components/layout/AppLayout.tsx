import { useEffect, useRef, useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import {
  Activity,
  Bot,
  ArrowLeftRight,
  Banknote,
  Scale,
  BarChart3,
  BookOpen,
  Briefcase,
  Building2,
  CalendarClock,
  HandCoins,
  Inbox,
  LayoutDashboard,
  Sparkles,
  TrendingDown,
  TrendingUp,
  Users,
  FolderKanban,
  Landmark,
  Menu,
  Settings,
  Upload,
  X,
  Wallet,
  type LucideIcon,
} from 'lucide-react'
import { usePendingCount } from '@/lib/approvals'
import { useAttention, usePendingCash } from '@/lib/attention'
import { useApplyBrand, useBrand } from '@/lib/brand'
import { useCompanies } from '@/lib/companies'
import { useAuthStore } from '@/stores/authStore'
import { usePermissions } from '@/lib/permissions'
import { BrandMark } from '@/components/ui/BrandMark'
import { CommandPalette } from '@/components/ui/CommandPalette'
import { Dialogs } from '@/components/ui/Dialogs'
import { Toasts } from '@/components/ui/Toasts'
import { AppFooter } from '@/components/layout/AppFooter'
import { AppHeader } from '@/components/layout/AppHeader'
import { NoticeBanner } from '@/features/whats-new/NoticeBanner'
import { WhatsNewMount } from '@/features/whats-new/WhatsNew'

type BadgeKey = 'overdue' | 'cash' | 'proposals'

interface NavItem {
  to: string
  label: string
  icon: LucideIcon
  /** Sólo se enseña a quien lleva la contabilidad (el API la reserva). */
  accounting?: boolean
  /** Contador de pendientes junto al nombre. */
  badge?: BadgeKey
}

/* El menú se agrupa por trabajo, no por tipo de registro: lo de todos los días
   arriba, lo que se debe y se cobra, la contabilidad y al final lo que se
   configura una vez. */
const NAV_SECTIONS: { label: string | null; items: NavItem[] }[] = [
  {
    label: null,
    items: [
      { to: '/', label: 'Inicio', icon: LayoutDashboard },
      { to: '/asistente', label: 'Asistente', icon: Sparkles },
    ],
  },
  {
    label: 'Día a día',
    items: [
      { to: '/caja', label: 'Caja', icon: Banknote, badge: 'cash' },
      { to: '/ingresos', label: 'Ingresos', icon: TrendingUp },
      { to: '/gastos', label: 'Gastos', icon: TrendingDown },
      { to: '/movimientos', label: 'Movimientos', icon: ArrowLeftRight },
      { to: '/cuentas', label: 'Cuentas', icon: Wallet },
    ],
  },
  {
    label: 'Por pagar y cobrar',
    items: [
      { to: '/por-pagar', label: 'Por pagar', icon: CalendarClock, badge: 'overdue' },
      { to: '/por-cobrar', label: 'Por cobrar', icon: HandCoins },
      { to: '/proveedores', label: 'Proveedores', icon: Building2 },
      { to: '/clientes', label: 'Clientes', icon: Users },
      { to: '/propuestas', label: 'Propuestas', icon: Inbox, badge: 'proposals' },
    ],
  },
  {
    label: 'Contabilidad',
    items: [
      { to: '/reportes', label: 'Reportes', icon: BarChart3 },
      { to: '/analisis', label: 'Análisis', icon: Activity },
      { to: '/contabilidad', label: 'Libros contables', icon: BookOpen, accounting: true },
      { to: '/conciliacion', label: 'Conciliación', icon: Scale },
      { to: '/patrimonio', label: 'Patrimonio', icon: Landmark },
      { to: '/proyectos', label: 'Proyectos', icon: FolderKanban },
    ],
  },
  {
    label: 'Configuración',
    items: [
      { to: '/importar', label: 'Importar', icon: Upload },
      { to: '/agentes', label: 'Agentes', icon: Bot },
      { to: '/despacho', label: 'Mis empresas', icon: Briefcase },
      { to: '/configuracion', label: 'Datos de la empresa', icon: Settings },
    ],
  },
]

/** Barra inferior en teléfono: lo que una cajera o el dueño abren a diario. */
const TAB_ITEMS: NavItem[] = [
  { to: '/', label: 'Inicio', icon: LayoutDashboard },
  { to: '/caja', label: 'Caja', icon: Banknote, badge: 'cash' },
  { to: '/gastos', label: 'Gastos', icon: TrendingDown },
  { to: '/ingresos', label: 'Ingresos', icon: TrendingUp },
]

const BADGE_TONES: Record<BadgeKey, string> = {
  overdue: 'bg-neg text-on-accent',
  cash: 'bg-warn text-on-accent',
  proposals: 'bg-accent text-on-accent',
}

const BADGE_TITLES: Record<BadgeKey, string> = {
  overdue: 'pagos vencidos',
  cash: 'cajas sin entregar hoy',
  proposals: 'pendientes de revisar',
}

function NavBadge({ kind, count, className = '' }: { kind: BadgeKey; count: number; className?: string }) {
  return (
    <span
      title={`${count} ${BADGE_TITLES[kind]}`}
      className={`figures min-w-[18px] rounded-full px-1.5 py-0.5 text-center text-[10px] font-semibold leading-none ${BADGE_TONES[kind]} ${className}`}
    >
      {count > 99 ? '99+' : count}
      <span className="sr-only"> {BADGE_TITLES[kind]}</span>
    </span>
  )
}

const QUICK_ACTIONS = [
  { to: '/ingresos?nuevo=1', label: 'Ingreso' },
  { to: '/gastos?nuevo=1', label: 'Gasto' },
  { to: '/por-cobrar?nueva=1', label: 'Cuenta por cobrar' },
  { to: '/por-pagar?nueva=1', label: 'Cuenta por pagar' },
  { to: '/movimientos?transferir=1', label: 'Traspaso' },
  { to: '/clientes?nuevo=1', label: 'Cliente' },
  { to: '/proveedores?nuevo=1', label: 'Proveedor' },
  { to: '/cuentas?nueva=1', label: 'Cuenta de dinero' },
]

export function AppLayout() {
  const [navOpen, setNavOpen] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const mainRef = useRef<HTMLElement>(null)
  const { pathname } = useLocation()

  // Quien se desplaza es <main>, no la ventana: al cambiar de pantalla se
  // regresa arriba (el navegador sólo lo haría con el scroll del documento).
  useEffect(() => {
    mainRef.current?.scrollTo({ top: 0 })
  }, [pathname])

  // ⌘K / Ctrl+K abre la paleta desde cualquier pantalla; Esc cierra el menú en teléfono.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setPaletteOpen((current) => !current)
      }
      if (event.key === 'Escape') setNavOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // El badge cuenta agentes, asistente y lo que espera autorización por igual.
  const pendingProposals = usePendingCount().data?.count ?? 0
  // Los mismos datos que «Lo que pide atención hoy» en Inicio: una sola consulta.
  const overdue = useAttention().data?.payables.overdue_count ?? 0
  const pendingCash = usePendingCash().data?.pending_count ?? 0
  const badges: Record<BadgeKey, number> = { overdue, cash: pendingCash, proposals: pendingProposals }

  // Mantiene al día las empresas y el rol del usuario. La autoridad siempre es
  // el backend: el rol aquí sólo decide qué navegación se enseña.
  useCompanies()
  const { canWrite, canAccounting } = usePermissions()
  const brand = useBrand()
  const companyName = useAuthStore((state) => state.organization?.name ?? '')
  useApplyBrand()

  return (
    /* El armazón es fijo: `relative` + `overflow-hidden` hacen de esta caja el
       bloque contenedor de todo lo posicionado de adentro, así nada (un
       `sr-only`, un tooltip) puede estirar el documento por debajo del pie. */
    <div className="app-shell relative flex h-full overflow-hidden">
      {navOpen ? (
        <div
          className="fixed inset-0 z-40 bg-black/50 lg:hidden"
          onClick={() => setNavOpen(false)}
          aria-hidden
        />
      ) : null}

      {/* La barra lateral hace una sola cosa: navegar. Identidad, acciones y
          usuario viven en el encabezado. */}
      <aside
        aria-label="Navegación principal"
        className={`app-rail fixed inset-y-0 left-0 z-50 flex w-64 max-w-[85vw] shrink-0 flex-col bg-rail text-rail-ink transition-transform lg:static lg:w-60 lg:translate-x-0 ${
          navOpen ? 'translate-x-0' : '-translate-x-full'
        }`}
      >
        <div className="relative">
          {brand ? (
            /* Empresa con marca propia: su logotipo manda; Atlas Financials firma en el pie. */
            <div className="px-5 pb-5 pt-5">
              <img src={brand.logo.light} alt={brand.name} className="h-auto w-full max-w-[180px] dark:hidden" />
              <img src={brand.logo.dark} alt={brand.name} className="hidden h-auto w-full max-w-[180px] dark:block" />
              <div className="figures mt-2 text-[9px] uppercase tracking-[0.2em] text-rail-muted">
                Finanzas y contabilidad
              </div>
            </div>
          ) : (
            <div className="flex items-center gap-2.5 px-5 pb-5 pt-5">
              <BrandMark className="h-7 w-auto shrink-0 text-rail-ink" />
              <div className="min-w-0">
                <div className="font-display text-base font-light leading-none tracking-tight">
                  <span className="font-medium">Atlas</span> <span className="text-rail-muted">ONE Financials</span>
                </div>
                <div className="mt-1 truncate text-[11px] text-rail-muted" title={companyName}>
                  {companyName || 'Finanzas y contabilidad'}
                </div>
              </div>
            </div>
          )}
          <button
            type="button"
            onClick={() => setNavOpen(false)}
            aria-label="Cerrar navegación"
            className="absolute right-2 top-3 rounded-lg p-2 text-rail-muted hover:bg-rail-hi/5 hover:text-rail-hi lg:hidden"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <nav className="rail-scroll flex-1 overflow-y-auto px-3 pb-4">
          {NAV_SECTIONS.map((section, index) => (
            <div key={index} className="mb-4">
              {section.label ? (
                <div className="px-2.5 pb-1.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-rail-muted">
                  {section.label}
                </div>
              ) : null}
              {section.items
                .filter((item) => !item.accounting || canAccounting)
                .map((item) => {
                  const Icon = item.icon
                  const count = item.badge ? badges[item.badge] : 0
                  return (
                    <NavLink
                      key={item.to}
                      to={item.to}
                      end={item.to === '/'}
                      onClick={() => setNavOpen(false)}
                      className={({ isActive }) =>
                        `relative mb-0.5 flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm transition-colors lg:py-1.5 ${
                          isActive
                            ? 'bg-rail-hi/10 font-medium text-rail-hi before:absolute before:inset-y-1.5 before:-left-3 before:w-[3px] before:rounded-r-full before:bg-accent'
                            : 'text-rail-ink/75 hover:bg-rail-hi/5 hover:text-rail-hi'
                        }`
                      }
                    >
                      {({ isActive }) => (
                        <>
                          <Icon
                            className={`h-4 w-4 shrink-0 ${isActive ? 'text-accent' : 'text-rail-muted'}`}
                          />
                          <span className="flex-1 truncate">{item.label}</span>
                          {item.badge && count > 0 ? <NavBadge kind={item.badge} count={count} /> : null}
                        </>
                      )}
                    </NavLink>
                  )
                })}
            </div>
          ))}
        </nav>

      </aside>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
      <Toasts />
      <Dialogs />
      <WhatsNewMount />

      {/* Encabezado y pie fijos; sólo el contenido central se desplaza. */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <AppHeader
          quickActions={canWrite ? QUICK_ACTIONS : []}
          onOpenNav={() => setNavOpen(true)}
          onOpenPalette={() => setPaletteOpen(true)}
        />
        {/* Avisos previos (mantenimiento): entre el encabezado y el contenido, fuera de lo que se desplaza. */}
        <NoticeBanner />
        {/* `relative`: lo absoluto de las pantallas se desplaza con ellas dentro
            de main en vez de medirse contra la ventana. */}
        <main ref={mainRef} className="relative min-w-0 flex-1 overflow-y-auto overflow-x-hidden">
          <div className="mx-auto min-w-0 max-w-6xl px-4 py-5 sm:px-6 sm:py-8 lg:px-8">
            <Outlet />
          </div>
        </main>
        <div className="hidden lg:block">
          <AppFooter />
        </div>

        {/* En teléfono: lo de diario a un toque del pulgar; «Más» abre el menú completo. */}
        <nav
          aria-label="Accesos rápidos"
          className="grid shrink-0 grid-cols-5 border-t border-border bg-surface pb-[env(safe-area-inset-bottom)] lg:hidden"
        >
          {TAB_ITEMS.map((item) => {
            const Icon = item.icon
            const count = item.badge ? badges[item.badge] : 0
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === '/'}
                className={({ isActive }) =>
                  `relative flex flex-col items-center justify-center gap-0.5 py-2 text-[11px] transition-colors ${
                    isActive ? 'font-medium text-accent' : 'text-muted hover:text-ink'
                  }`
                }
              >
                <span className="relative">
                  <Icon className="h-5 w-5" aria-hidden />
                  {item.badge && count > 0 ? (
                    <NavBadge kind={item.badge} count={count} className="absolute -right-3 -top-1.5" />
                  ) : null}
                </span>
                {item.label}
              </NavLink>
            )
          })}
          <button
            type="button"
            onClick={() => setNavOpen(true)}
            className="relative flex flex-col items-center justify-center gap-0.5 py-2 text-[11px] text-muted transition-colors hover:text-ink"
          >
            <span className="relative">
              <Menu className="h-5 w-5" aria-hidden />
              {overdue + pendingProposals > 0 ? (
                <span className="absolute -right-1 -top-0.5 h-2 w-2 rounded-full bg-neg" aria-hidden />
              ) : null}
            </span>
            Más
          </button>
        </nav>
      </div>
    </div>
  )
}
