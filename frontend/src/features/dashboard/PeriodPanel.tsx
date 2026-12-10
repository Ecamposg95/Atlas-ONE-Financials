/** HU-10.a · Selector de periodo y «Resultados del periodo» de Inicio.
 *  Ventas, gastos, utilidad, categorías y sucursales siguen el periodo; el
 *  dinero, los pagos de la semana y lo que pide atención son de hoy. */

import { Link } from 'react-router-dom'
import { Button } from '@/components/ui/Button'
import { Segmented } from '@/components/ui/Segmented'
import { formatDayMonthYear, formatMoney } from '@/lib/format'
import type { DashboardSummary, DashboardSummaryExclusion } from '@/types/api'
import { PERIOD_OPTIONS, rangeLabel, rangeProblem, type PeriodKey, type PeriodSelection } from './period'
import { DateInput } from '@/components/ui/DateInput'

export function PeriodSelector({
  selection,
  resolved,
  onChange,
}: {
  selection: PeriodSelection
  /** El periodo que resolvió el backend (fechas de la empresa). */
  resolved?: { start: string; end: string }
  onChange: (changes: Record<string, string>) => void
}) {
  const choose = (key: PeriodKey) => {
    if (key === 'rango') {
      // Arranca el rango con lo que se estaba viendo: nadie quiere teclear dos fechas desde cero.
      onChange({ periodo: 'rango', desde: selection.desde || resolved?.start || '', hasta: selection.hasta || resolved?.end || '' })
    } else {
      onChange({ periodo: key === 'mes' ? '' : key, desde: '', hasta: '' })
    }
  }
  const problem = rangeProblem(selection)

  return (
    <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Periodo">
      <span className="text-xs text-muted">Periodo</span>
      <Segmented size="sm" options={PERIOD_OPTIONS} value={selection.key} onChange={choose} />
      {selection.key === 'rango' ? (
        <span className="flex flex-wrap items-center gap-1.5 text-xs text-muted">
          <DateInput
            aria-label="Desde"
            value={selection.desde}
            max={selection.hasta || undefined}
            onChange={(event) => onChange({ desde: event.target.value })}
            className="figures rounded-lg border border-border bg-surface px-2 py-1 text-sm text-ink"
          />
          <span>a</span>
          <DateInput
            aria-label="Hasta"
            value={selection.hasta}
            min={selection.desde || undefined}
            onChange={(event) => onChange({ hasta: event.target.value })}
            className="figures rounded-lg border border-border bg-surface px-2 py-1 text-sm text-ink"
          />
          {problem ? <span className="text-neg">{problem} Mientras, ves este mes.</span> : null}
        </span>
      ) : resolved ? (
        <span className="figures text-xs text-muted">{rangeLabel(resolved.start, resolved.end)}</span>
      ) : null}
    </div>
  )
}

function Delta({ current, previous, upIsGood }: { current: number; previous: number; upIsGood: boolean }) {
  const diff = current - previous
  if (previous === 0 && current === 0) return <span className="text-xs text-muted">sin movimiento</span>
  // Contra cero no hay comparación honesta: «+$900 mil» sólo repite la cifra.
  if (previous === 0) return <span className="text-xs text-muted">sin base para comparar</span>
  if (diff === 0) return <span className="text-xs text-muted">igual</span>
  const good = diff > 0 === upIsGood
  const pct = Math.abs((diff / Math.abs(previous)) * 100)
  return (
    <span className={`figures rounded px-1.5 py-0.5 text-xs font-medium ${good ? 'bg-accent/10 text-accent' : 'bg-neg/10 text-neg'}`}>
      {diff > 0 ? '+' : '−'}
      {formatMoney(Math.abs(diff))}
      {pct < 1000 ? ` · ${pct.toFixed(0)}%` : ''}
    </span>
  )
}

function Figure({
  label,
  value,
  previous,
  upIsGood,
  tone,
  compare,
}: {
  label: string
  value: number
  previous: number
  upIsGood: boolean
  tone?: 'neg'
  /** Falso cuando el periodo anterior es de antes de usar Atlas. */
  compare: boolean
}) {
  return (
    <div className="min-w-0">
      <p className="text-xs text-muted">{label}</p>
      <p className={`figures mt-0.5 text-2xl ${tone === 'neg' ? 'text-neg' : 'text-ink'}`}>{formatMoney(value)}</p>
      {compare ? (
        <p className="mt-1 flex flex-wrap items-center gap-1 text-xs text-muted">
          <Delta current={value} previous={previous} upIsGood={upIsGood} />
          {previous !== 0 ? <span className="figures">antes {formatMoney(previous)}</span> : null}
        </p>
      ) : null}
    </div>
  )
}

export function PeriodResultsSkeleton() {
  return (
    <section className="panel p-4" aria-busy="true" aria-label="Cargando resultados del periodo">
      <div className="h-3.5 w-40 animate-pulse rounded bg-surface-2" />
      <div className="mt-4 grid gap-4 sm:grid-cols-3">
        {[0, 1, 2].map((i) => (
          <div key={i} className="h-14 animate-pulse rounded bg-surface-2" />
        ))}
      </div>
    </section>
  )
}

export function PeriodResultsPanel({ summary }: { summary: DashboardSummary }) {
  const { period } = summary
  const revenue = Number(summary.monthly_revenue)
  const expenses = Number(summary.monthly_expenses)
  const profit = Number(summary.monthly_profit)
  const categories = summary.expense_categories.slice(0, 5)
  const topCategory = Math.max(1, ...categories.map((row) => Number(row.amount)))
  const compare = summary.comparison?.available ?? true
  const previousEmpty = !compare || (Number(summary.previous_revenue) === 0 && Number(summary.previous_expenses) === 0)
  const empty = revenue === 0 && expenses === 0 && previousEmpty
  const started = summary.comparison?.tracking_start ?? null
  // R3-12: lo que se quitó de ventas por proyectos marcados fuera de ingresos y (L4-12) ingresos excluidos de ventas.
  const excluded = Number((summary as DashboardSummary & Partial<DashboardSummaryExclusion>).excluded_revenue ?? 0)

  return (
    <section className="panel p-4" aria-label={`Resultados del periodo ${rangeLabel(period.start, period.end)}`}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
        <h2 className="text-[13px] font-medium text-ink-soft">Resultados del periodo</h2>
        <span className="figures text-xs text-muted">
          {rangeLabel(period.start, period.end)}
          {compare ? ` · comparado con ${rangeLabel(period.previous_start, period.previous_end)}` : ''}
        </span>
      </div>
      {!compare && started ? (
        <p className="mt-2 inline-flex items-center gap-1.5 rounded-md bg-surface-2 px-2 py-1 text-xs text-ink-soft">
          Sin comparativo: empezaste en Atlas Financials el {formatDayMonthYear(started)} y el periodo anterior es de antes.
        </p>
      ) : null}

      {empty ? (
        <div className="mt-4 flex flex-col items-center justify-center rounded-lg border border-dashed border-border px-4 py-6 text-center">
          <p className="text-sm text-ink">Sin ventas ni gastos en este periodo</p>
          <p className="mt-1 text-xs text-muted">Elige otro periodo o registra tu primera venta.</p>
          <Link to="/ingresos" className="mt-3">
            <Button variant="secondary">Registrar una venta</Button>
          </Link>
        </div>
      ) : (
        <div className="mt-3 grid gap-4 lg:grid-cols-[1fr_1fr_1fr_1.3fr]">
          <Figure label="Ventas" value={revenue} previous={Number(summary.previous_revenue)} upIsGood compare={compare} />
          <Figure label="Gastos" value={expenses} previous={Number(summary.previous_expenses)} upIsGood={false} compare={compare} />
          <Figure
            label="Utilidad"
            value={profit}
            previous={Number(summary.previous_profit)}
            upIsGood
            tone={profit < 0 ? 'neg' : undefined}
            compare={compare}
          />
          <div className="min-w-0">
            <p className="text-xs text-muted">Gastos pagados por categoría</p>
            {categories.length === 0 ? (
              <p className="mt-1 text-xs text-muted">Sin gastos pagados en el periodo.</p>
            ) : (
              <ul className="mt-1 space-y-1">
                {categories.map((row) => (
                  <li key={row.category} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-2 text-xs">
                    <span className="truncate text-ink">{row.category}</span>
                    <span className="figures text-right text-ink-soft">{formatMoney(row.amount)}</span>
                    <span className="col-span-2 block h-1 rounded-sm bg-surface-2">
                      <span className="block h-1 rounded-sm bg-accent" style={{ width: `${(Number(row.amount) / topCategory) * 100}%` }} />
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
      <p className="mt-3 text-[11px] text-muted">
        Ventas y gastos sin IVA, de tu contabilidad. El dinero y los pendientes de arriba son de hoy.
        {excluded > 0
          ? ` Las ventas no incluyen ${formatMoney(excluded)} excluidos (proyectos que no cuentan como ingreso o ingresos excluidos de ventas).`
          : ''}
      </p>
    </section>
  )
}
