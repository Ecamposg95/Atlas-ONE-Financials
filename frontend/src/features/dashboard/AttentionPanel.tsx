/** Inicio «Lo que pide atención hoy»: saludo con la fecha de la empresa y la
 *  lista corta de pendientes que no esperan, del más urgente al menos. Cada
 *  renglón dice cuántos, cuánto y a dónde ir. Sin pendientes, lo celebra. */

import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { AlertCircle, Banknote, CalendarCheck, CalendarClock, CheckCircle2, ChevronRight, Clock, Receipt, ShieldCheck } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { deliveryAge, mostOverdue } from '@/features/cash/deliveryAge'
import { useAttention, usePendingCash } from '@/lib/attention'
import { formatMoney, formatMonthYear } from '@/lib/format'
import { usePermissions } from '@/lib/permissions'
import { useAuthStore } from '@/stores/authStore'
import type { DashboardApprovals } from '@/types/api'

type Tone = 'neg' | 'warn' | 'info'

interface Action {
  to: string
  label: string
}

interface Item {
  key: string
  tone: Tone
  icon: LucideIcon
  title: ReactNode
  detail?: ReactNode
  amount?: string
  actions: Action[]
}

const TONE_ICON: Record<Tone, string> = {
  neg: 'bg-neg/10 text-neg',
  warn: 'bg-warn/10 text-warn',
  info: 'bg-accent-soft text-accent',
}

function plural(count: number, one: string, many: string) {
  return `${count.toLocaleString('es-MX')} ${count === 1 ? one : many}`
}

function parseIso(iso: string): Date {
  const [year, month, day] = iso.split('-').map(Number)
  return new Date(year, month - 1, day)
}

function nextDay(iso: string): string {
  const date = parseIso(iso)
  date.setDate(date.getDate() + 1)
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${date.getFullYear()}-${month}-${day}`
}

function greeting(hour: number) {
  if (hour < 12) return 'Buenos días'
  if (hour < 19) return 'Buenas tardes'
  return 'Buenas noches'
}

function longDate(iso: string) {
  const label = parseIso(iso).toLocaleDateString('es-MX', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
  return label.charAt(0).toUpperCase() + label.slice(1)
}

function AttentionRow({ item }: { item: Item }) {
  const Icon = item.icon
  const [primary, ...rest] = item.actions
  return (
    <li className="relative flex items-center gap-3 px-4 py-3 transition-colors hover:bg-surface-2/60 sm:px-5">
      <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full ${TONE_ICON[item.tone]}`}>
        <Icon className="h-4 w-4" aria-hidden />
      </span>
      <div className="min-w-0 flex-1">
        <div className="text-sm font-medium text-ink">
          {/* El renglón entero lleva a la acción principal (área táctil amplia). */}
          <Link to={primary.to} className="after:absolute after:inset-0 after:content-[''] focus-visible:ring-0 focus-visible:ring-offset-0 focus-visible:after:ring-2 focus-visible:after:ring-inset focus-visible:after:ring-accent">
            {item.title}
          </Link>
        </div>
        {item.detail ? <div className="mt-0.5 truncate text-xs text-muted">{item.detail}</div> : null}
        {rest.length > 0 ? (
          <div className="relative z-10 mt-1 flex flex-wrap gap-x-3 text-xs">
            {rest.map((action) => (
              <Link key={action.to} to={action.to} className="font-medium text-accent hover:underline">
                {action.label} →
              </Link>
            ))}
          </div>
        ) : null}
      </div>
      {item.amount ? (
        <span className={`figures shrink-0 text-sm font-medium ${item.tone === 'neg' ? 'text-neg' : 'text-ink'}`}>
          {formatMoney(item.amount)}
        </span>
      ) : null}
      <span className="hidden shrink-0 items-center gap-0.5 text-xs font-medium text-accent sm:flex">
        {primary.label}
        <ChevronRight className="h-3.5 w-3.5" aria-hidden />
      </span>
      <ChevronRight className="h-4 w-4 shrink-0 text-muted sm:hidden" aria-hidden />
    </li>
  )
}

export function AttentionPanel({ approvals }: { approvals?: DashboardApprovals }) {
  const user = useAuthStore((state) => state.user)
  const organization = useAuthStore((state) => state.organization)
  const { canWrite, canAccounting } = usePermissions()

  const attentionQuery = useAttention()
  const cashQuery = usePendingCash()
  const data = attentionQuery.data
  const cash = cashQuery.data

  const firstName = (user?.name ?? '').split(' ')[0]
  const items: Item[] = []

  if (data && data.payables.overdue_count > 0) {
    items.push({
      key: 'overdue',
      tone: 'neg',
      icon: AlertCircle,
      title: plural(data.payables.overdue_count, 'pago vencido', 'pagos vencidos'),
      detail: 'Cuentas por pagar con fecha de pago anterior a hoy',
      amount: data.payables.overdue_amount,
      actions: [{ to: '/por-pagar', label: 'Ver y pagar' }],
    })
  }
  if (approvals?.can_authorize && approvals.pending.length > 0) {
    const [first] = approvals.pending
    items.push({
      key: 'approvals',
      tone: 'warn',
      icon: ShieldCheck,
      title: `${approvals.pending.length === 1 ? '1 pago espera' : `${approvals.pending.length} pagos esperan`} tu autorización`,
      detail: first.summary,
      actions: [{ to: '/propuestas?fuente=approval', label: 'Revisar' }],
    })
  }
  if (cash && cash.pending_count > 0) {
    const worst = mostOverdue(cash.items)
    items.push({
      key: 'cash',
      tone: 'warn',
      icon: Banknote,
      title: `${plural(cash.pending_count, 'caja', 'cajas')} de sucursal sin entregar`,
      detail: worst ? `${worst.account_name}: ${deliveryAge(worst).toLowerCase()}` : undefined,
      amount: cash.pending_amount,
      actions: [{ to: '/caja', label: 'Cortar y entregar' }],
    })
  }
  if (data && data.payables.upcoming_count > 0) {
    items.push({
      key: 'upcoming',
      tone: 'info',
      icon: CalendarClock,
      title: `${plural(data.payables.upcoming_count, 'pago vence', 'pagos vencen')} en los próximos ${data.payables.upcoming_days} días`,
      detail: 'Para que el dinero esté listo a tiempo',
      amount: data.payables.upcoming_amount,
      actions: [{ to: '/por-pagar', label: 'Ver calendario' }],
    })
  }
  if (data && canWrite) {
    const { income_count: incomes, expense_count: expenses } = data.unclassified
    if (incomes + expenses > 0) {
      const parts = [
        expenses > 0 ? plural(expenses, 'gasto', 'gastos') : null,
        incomes > 0 ? plural(incomes, 'venta', 'ventas') : null,
      ].filter(Boolean)
      const actions: Action[] = []
      if (expenses > 0) actions.push({ to: '/gastos?iva=UNCLASSIFIED', label: 'Clasificar gastos' })
      if (incomes > 0) actions.push({ to: '/ingresos?iva=UNCLASSIFIED', label: 'Clasificar ventas' })
      items.push({
        key: 'iva',
        tone: 'info',
        icon: Receipt,
        title: `${parts.join(' y ')} con IVA sin clasificar`,
        detail: 'Sin clasificar no cuentan bien en tu reporte de IVA',
        actions,
      })
    }
    const { income_count: futureIncomes, expense_count: futureExpenses } = data.future_dated
    if (futureIncomes + futureExpenses > 0) {
      const from = nextDay(data.today)
      const actions: Action[] = []
      if (futureExpenses > 0) actions.push({ to: `/gastos?desde=${from}`, label: 'Revisar gastos' })
      if (futureIncomes > 0) actions.push({ to: `/ingresos?desde=${from}`, label: 'Revisar ventas' })
      items.push({
        key: 'future',
        tone: 'info',
        icon: Clock,
        title: `${plural(futureIncomes + futureExpenses, 'operación', 'operaciones')} con fecha futura`,
        detail: '¿Es la fecha correcta? Aún no cuentan en el dinero de hoy',
        actions,
      })
    }
  }
  if (data && canAccounting && data.can_close_months && data.open_months.count > 0) {
    const oldest = data.open_months.oldest ? formatMonthYear(parseIso(data.open_months.oldest)) : null
    items.push({
      key: 'months',
      tone: 'info',
      icon: CalendarCheck,
      title: `${plural(data.open_months.count, 'mes terminado', 'meses terminados')} sin cerrar`,
      detail: oldest ? `Desde ${oldest.toLowerCase()}: cerrarlos protege lo que ya declaraste` : undefined,
      actions: [{ to: '/contabilidad?vista=periodos', label: 'Cerrar meses' }],
    })
  }

  const loading = attentionQuery.isLoading
  const hour = new Date().getHours()

  return (
    <section className="panel overflow-hidden" aria-labelledby="attention-title">
      <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-1 border-b border-border px-4 py-4 sm:px-5">
        <div className="min-w-0">
          <h1 className="font-display text-xl font-light tracking-tight text-ink sm:text-2xl">
            {greeting(hour)}
            {firstName ? <>, <span className="font-medium">{firstName}</span></> : null}
          </h1>
          <p className="mt-0.5 truncate text-sm text-muted">
            {data ? longDate(data.today) : ' '}
            {organization?.name ? <> · {organization.name}</> : null}
          </p>
        </div>
        <h2 id="attention-title" className="text-[11px] font-semibold uppercase tracking-[0.14em] text-muted">
          Lo que pide atención hoy
        </h2>
      </div>

      {loading ? (
        <ul className="divide-y divide-border" aria-busy="true">
          {[0, 1, 2].map((index) => (
            <li key={index} className="flex items-center gap-3 px-4 py-3 sm:px-5">
              <span className="h-9 w-9 animate-pulse rounded-full bg-surface-2" />
              <span className="h-4 flex-1 animate-pulse rounded bg-surface-2" />
              <span className="h-4 w-20 animate-pulse rounded bg-surface-2" />
            </li>
          ))}
        </ul>
      ) : attentionQuery.isError ? (
        <div className="flex flex-wrap items-center gap-3 px-4 py-4 text-sm text-muted sm:px-5">
          No se pudieron cargar los pendientes.
          <button type="button" className="font-medium text-accent hover:underline" onClick={() => attentionQuery.refetch()}>
            Reintentar
          </button>
        </div>
      ) : items.length === 0 ? (
        <div className="flex items-center gap-3 px-4 py-4 sm:px-5">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-pos/10 text-pos">
            <CheckCircle2 className="h-4 w-4" aria-hidden />
          </span>
          <div>
            <div className="text-sm font-medium text-ink">Todo en orden por hoy</div>
            <div className="text-xs text-muted">Sin pagos vencidos, cajas pendientes ni operaciones por clasificar.</div>
          </div>
        </div>
      ) : (
        <ul className="divide-y divide-border">
          {items.map((item) => (
            <AttentionRow key={item.key} item={item} />
          ))}
        </ul>
      )}
    </section>
  )
}
