import { downloadErrorMessage, downloadFile } from '@/lib/download'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { TREATMENT_LABELS } from '@/lib/taxes'
import { api } from '@/api/client'
import {
  DimensionFilterSelects,
  dimensionParams,
  type DimensionValues,
} from '@/components/ui/DimensionFields'
import { Money } from '@/components/ui/Money'
import { NoComparison, canCompare } from '@/components/ui/NoComparison'
import { PageHeader } from '@/components/ui/PageHeader'
import { Card, Table } from '@/components/ui/Table'
import { comparableSince, formatCompact, formatDate, formatDayMonthYear, formatMonth, formatMoney, monthStart, today } from '@/lib/format'
import type {
  AgingReport,
  BalanceSheet,
  ComparisonStatus,
  CashFlow,
  CashFlowOpening,
  NetWorth,
  ProfitLoss,
  ProfitLossExclusion,
  ReportLine,
  SalesByMethod,
  VatReport,
} from '@/types/api'
import { toast } from '@/stores/toastStore'
import { DateInput } from '@/components/ui/DateInput'
import { previousPeriod, rangeLabel } from '@/features/dashboard/period'

type Tab = 'pl' | 'balance' | 'flow' | 'ventas' | 'iva' | 'cartera' | 'patrimonio'

function rangeForPeriod(period: string): { start: string; end: string } {
  const now = new Date()
  if (period === 'prev') {
    const start = new Date(now.getFullYear(), now.getMonth() - 1, 1)
    const end = new Date(now.getFullYear(), now.getMonth(), 0)
    const iso = (d: Date) =>
      `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    return { start: iso(start), end: iso(end) }
  }
  if (period === 'year') {
    return { start: `${now.getFullYear()}-01-01`, end: today() }
  }
  return { start: monthStart(), end: today() }
}

/** Variación contra el periodo anterior de la misma duración. Sin base previa
 *  no se inventa un porcentaje: la línea se marca como nueva. */
function LineDelta({
  current,
  previous,
  goodWhenUp,
  zeroLabel,
}: {
  current: number
  previous: number | undefined
  goodWhenUp: boolean
  /** Qué decir cuando el periodo va en cero y el anterior no: «sin ventas», no «▼ 100 %». */
  zeroLabel: string
}) {
  // Un código ausente en el periodo anterior significa cero, no "sin dato".
  const base = previous ?? 0
  if (base === 0) {
    return current !== 0 ? (
      <span className="text-[10px] font-medium uppercase tracking-wider text-muted">nuevo</span>
    ) : null
  }
  if (current === 0) {
    return (
      <span className="text-[11px] text-muted" title={`Periodo anterior: ${formatMoney(base)}`}>
        {zeroLabel}
      </span>
    )
  }
  const change = ((current - base) / Math.abs(base)) * 100
  if (!Number.isFinite(change) || Math.abs(change) < 0.5) return null
  const up = change >= 0
  const good = goodWhenUp ? up : !up
  return (
    <span
      className={`figures text-[11px] font-medium ${good ? 'text-pos' : 'text-neg'}`}
      title={`Periodo anterior: ${formatMoney(base)}`}
    >
      {up ? '▲' : '▼'} {Math.abs(change).toFixed(0)}%
    </span>
  )
}

function ReportSection({
  title,
  lines,
  total,
  totalLabel,
  previous,
  previousTotal,
  goodWhenUp = true,
  zeroLabel = 'sin movimiento',
}: {
  title: string
  lines: ReportLine[]
  total: number
  totalLabel: string
  /** Importes del periodo anterior por código de cuenta, para el delta por línea. */
  previous?: Map<string, number>
  previousTotal?: number
  goodWhenUp?: boolean
  zeroLabel?: string
}) {
  return (
    <div>
      <h3 className="mb-2 text-xs font-medium uppercase tracking-wide text-muted">{title}</h3>
      <div className="divide-y divide-border">
        {lines.length === 0 ? (
          <p className="py-2 text-sm text-muted">Sin movimientos en el periodo.</p>
        ) : (
          lines.map((line) => (
            <div key={line.code} className="flex items-center justify-between gap-3 py-1.5 text-sm">
              <span>
                <span className="figures mr-2 text-xs text-muted">{line.code}</span>
                {line.name}
              </span>
              <span className="flex items-baseline gap-2.5">
                {previous ? (
                  <LineDelta
                    current={line.amount}
                    previous={previous.get(line.code)}
                    goodWhenUp={goodWhenUp}
                    zeroLabel={zeroLabel}
                  />
                ) : null}
                <span className="figures">{formatMoney(line.amount)}</span>
              </span>
            </div>
          ))
        )}
      </div>
      <div className="mt-2 flex items-center justify-between border-t-2 border-ink/70 pt-2 text-sm font-semibold">
        <span>{totalLabel}</span>
        <span className="flex items-baseline gap-2.5">
          {previous && previousTotal !== undefined ? (
            <LineDelta current={total} previous={previousTotal} goodWhenUp={goodWhenUp} zeroLabel={zeroLabel} />
          ) : null}
          <Money value={total} />
        </span>
      </div>
    </div>
  )
}

/** El patrimonio sin comparación es un número suelto: importa hacia dónde va. */
function DeltaSinceLastMonth({ value, comparison }: { value: number | string; comparison?: ComparisonStatus }) {
  if (!canCompare(comparison)) return <NoComparison comparison={comparison} className="text-sm" />
  const amount = Number(value)
  if (!amount) return <span className="text-sm text-muted">Sin cambio desde el mes pasado</span>
  const up = amount > 0
  return (
    <span className={`figures text-sm font-medium ${up ? 'text-pos' : 'text-neg'}`}>
      {up ? '▲' : '▼'} {formatMoney(Math.abs(amount))} desde el mes pasado
    </span>
  )
}

/** Delta del DSO: en cobranza, bajar días es bueno; en pagos el dato se
 *  muestra neutro — pagar más lento no es una virtud que celebrar. */
function DsoDelta({
  current,
  previous,
  kind,
  comparison,
}: {
  current: number
  previous: number | null
  kind: 'receivable' | 'payable'
  comparison?: ComparisonStatus
}) {
  if (!canCompare(comparison)) return <NoComparison comparison={comparison} />
  // null = hace un mes no había cartera; 0 = existía y no llevaba atraso.
  if (previous === null) {
    return <span className="text-xs text-muted">sin cartera hace un mes</span>
  }
  const change = current - previous
  if (change === 0) {
    return <span className="text-xs text-muted">igual que hace un mes</span>
  }
  const down = change < 0
  const tone =
    kind === 'receivable' ? (down ? 'text-pos' : 'text-neg') : 'text-muted'
  return (
    <span className={`figures text-sm font-semibold ${tone}`}>
      {down ? '▼' : '▲'} {Math.abs(change)} {Math.abs(change) === 1 ? 'día' : 'días'} vs hace un mes
    </span>
  )
}

/** Qué reporte sabe exportarse a Excel (.xlsx) y con qué nombre lo pide el backend. */
const EXPORT_REPORTS: Partial<Record<Tab, string>> = {
  pl: 'profit-loss',
  balance: 'balance-sheet',
  ventas: 'sales-by-method',
  iva: 'iva',
  cartera: 'aging',
}

const TAB_KEYS: Tab[] = ['pl', 'balance', 'flow', 'ventas', 'iva', 'cartera', 'patrimonio']

/** R3-12: cuánto se quitó de ingresos por proyectos marcados, para cuadrar
 *  contra la balanza, y el atajo para verlo todo. */
function ExcludedRevenueNote({
  total,
  incomesCount = 0,
  incomesTotal = 0,
  start,
  end,
  includeExcluded,
  onToggle,
}: {
  total: number
  /** L4-12: ingresos sueltos marcados «Excluido de ventas» (parte de `total`). */
  incomesCount?: number
  incomesTotal?: number
  start: string
  end: string
  includeExcluded: boolean
  onToggle: () => void
}) {
  if (!includeExcluded && !Number(total)) return null
  const fromProjects = Number(total) - Number(incomesTotal)
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-surface-2 px-3 py-2 text-xs text-muted">
      {includeExcluded ? (
        <span>Incluye los proyectos marcados «No cuenta como ingreso» y los ingresos excluidos de ventas.</span>
      ) : (
        <span>
          Excluido: <span className="figures text-ink">{formatMoney(total)}</span>
          {incomesCount > 0 ? (
            <>
              {fromProjects > 0 ? (
                <>
                  {' '}
                  (<span className="figures">{formatMoney(fromProjects)}</span> de proyectos que no cuentan como
                  ingreso y{' '}
                </>
              ) : (
                ' ('
              )}
              <Link
                to={`/ingresos?excluidos=1&desde=${start}&hasta=${end}`}
                className="font-medium text-accent underline-offset-2 hover:underline"
              >
                {incomesCount} {incomesCount === 1 ? 'ingreso excluido' : 'ingresos excluidos'} por{' '}
                <span className="figures">{formatMoney(incomesTotal)}</span>
              </Link>
              )
            </>
          ) : (
            ' de proyectos que no cuentan como ingreso'
          )}
          . Ingresos + excluido = lo que dice la balanza.
        </span>
      )}
      <button type="button" onClick={onToggle} className="font-medium text-accent hover:underline">
        {includeExcluded ? 'Quitar lo excluido' : 'Ver con todo'}
      </button>
    </div>
  )
}

export function ReportsPage() {
  // La pestaña vive en la URL: compartible con el contador y sobrevive a recargar.
  const [searchParams, setSearchParams] = useSearchParams()
  const requested = searchParams.get('vista') as Tab | null
  const tab: Tab = requested && TAB_KEYS.includes(requested) ? requested : 'pl'
  const setTab = (next: Tab) => setSearchParams(next === 'pl' ? {} : { vista: next })
  const [period, setPeriod] = useState('current')
  const [customRange, setCustomRange] = useState({ start: monthStart(), end: today() })
  const { start, end } =
    period === 'custom' && customRange.start && customRange.end
      ? customRange
      : rangeForPeriod(period)

  // L3-8: el periodo anterior con la misma regla que Inicio. «Este mes» (1–8 dic)
  // contra los mismos días del mes anterior (1–8 nov), no contra los 8 días
  // pegados; un rango libre, contra los días pegados de la misma duración.
  const previousRange = previousPeriod(start, end)

  // Unidad y contribuyente viven en la URL junto con la pestaña: "el estado de
  // resultados de Morelos" se manda al contador como enlace.
  const dimensions: DimensionValues = {
    business_unit_id: searchParams.get('unidad') ?? '',
    fiscal_entity_id: searchParams.get('contribuyente') ?? '',
  }
  const setDimensions = (next: Partial<DimensionValues>) => {
    const merged = { ...dimensions, ...next }
    const params = new URLSearchParams(searchParams)
    if (merged.business_unit_id) params.set('unidad', merged.business_unit_id)
    else params.delete('unidad')
    if (merged.fiscal_entity_id) params.set('contribuyente', merged.fiscal_entity_id)
    else params.delete('contribuyente')
    setSearchParams(params, { replace: true })
  }
  const dims = new URLSearchParams(dimensionParams(dimensions)).toString()
  const withDims = (query: string) => (dims ? `${query}&${dims}` : query)

  // R3-12: por omisión, los proyectos marcados «No cuenta como ingreso» salen
  // de las ventas. `todos=1` en la URL los devuelve (el estado del libro).
  const includeExcluded = searchParams.get('todos') === '1'
  const setIncludeExcluded = (next: boolean) => {
    const params = new URLSearchParams(searchParams)
    if (next) params.set('todos', '1')
    else params.delete('todos')
    setSearchParams(params, { replace: true })
  }
  const withExclusion = (query: string) => withDims(includeExcluded ? `${query}&include_excluded=true` : query)

  const profitLossQuery = useQuery({
    queryKey: ['reports', 'pl', start, end, dims, includeExcluded],
    queryFn: async () =>
      (
        await api.get<ProfitLoss & ProfitLossExclusion>(
          withExclusion(`/reports/profit-loss?start=${start}&end=${end}`),
        )
      ).data,
    enabled: tab === 'pl',
  })
  const previousProfitLossQuery = useQuery({
    queryKey: ['reports', 'pl-prev', previousRange.start, previousRange.end, dims, includeExcluded],
    queryFn: async () =>
      (
        await api.get<ProfitLoss>(
          withExclusion(`/reports/profit-loss?start=${previousRange.start}&end=${previousRange.end}`),
        )
      ).data,
    enabled: tab === 'pl',
  })
  const balanceQuery = useQuery({
    queryKey: ['reports', 'balance', end, dims],
    queryFn: async () =>
      (await api.get<BalanceSheet>(withDims(`/reports/balance-sheet?as_of=${end}`))).data,
    enabled: tab === 'balance',
  })
  const vatQuery = useQuery({
    queryKey: ['reports', 'iva', start, end, dims],
    queryFn: async () => (await api.get<VatReport>(withDims(`/reports/iva?start=${start}&end=${end}`))).data,
    enabled: tab === 'iva',
  })
  const flowQuery = useQuery({
    queryKey: ['reports', 'flow', start, end, dims],
    queryFn: async () =>
      (await api.get<CashFlow & CashFlowOpening>(withDims(`/reports/cash-flow?start=${start}&end=${end}`)))
        .data,
    enabled: tab === 'flow',
  })
  const salesQuery = useQuery({
    queryKey: ['reports', 'ventas', start, end, dims, includeExcluded],
    queryFn: async () =>
      (await api.get<SalesByMethod>(withExclusion(`/reports/sales-by-method?start=${start}&end=${end}`))).data,
    enabled: tab === 'ventas',
  })
  const [agingKind, setAgingKind] = useState<'receivable' | 'payable'>('receivable')
  const agingQuery = useQuery({
    queryKey: ['reports', 'aging', agingKind],
    queryFn: async () => (await api.get<AgingReport>(`/reports/aging?kind=${agingKind}`)).data,
    enabled: tab === 'cartera',
  })
  const netWorthQuery = useQuery({
    queryKey: ['reports', 'net-worth'],
    queryFn: async () => (await api.get<NetWorth>('/reports/net-worth?months=12')).data,
    enabled: tab === 'patrimonio',
  })

  const trackingStart = profitLossQuery.data?.tracking_start ?? null
  const comparable = comparableSince(previousRange.start, previousRange.end, trackingStart)
  const previousByCode = previousProfitLossQuery.data && comparable
    ? {
        revenue: new Map(
          previousProfitLossQuery.data.revenue.map((line) => [line.code, line.amount]),
        ),
        expenses: new Map(
          previousProfitLossQuery.data.expenses.map((line) => [line.code, line.amount]),
        ),
      }
    : undefined

  const tabs: { key: Tab; label: string }[] = [
    { key: 'pl', label: 'Estado de resultados' },
    { key: 'balance', label: 'Balance general' },
    { key: 'flow', label: 'Flujo de efectivo' },
    { key: 'ventas', label: 'Ventas por forma de cobro' },
    { key: 'iva', label: 'IVA' },
    { key: 'cartera', label: 'Cartera' },
    { key: 'patrimonio', label: 'Patrimonio' },
  ]

  return (
    <div>
      <PageHeader
        title="Reportes"
        description="Lo que dicen tus números, directo del libro contable."
        actions={
          EXPORT_REPORTS[tab] ? (
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => {
                  // Con la sesión del usuario: el enlace directo respondía 401.
                  downloadFile(
                    `/reports/${EXPORT_REPORTS[tab]}/xlsx`,
                    {
                      start,
                      end,
                      ...dimensionParams(dimensions),
                      ...(includeExcluded ? { include_excluded: 'true' } : {}),
                    },
                    'reporte.xlsx',
                  ).catch(
                    async (err) => toast(await downloadErrorMessage(err), 'neg'),
                  )
                }}
                className="rounded-lg border border-border bg-surface px-3 py-1.5 text-xs font-medium text-muted transition-colors hover:text-ink"
              >
                Descargar Excel
              </button>
              <button
                type="button"
                onClick={() => window.print()}
                className="rounded-lg border border-border bg-surface px-3 py-1.5 text-xs font-medium text-muted transition-colors hover:text-ink"
              >
                Imprimir o PDF
              </button>
            </div>
          ) : null
        }
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          {/* max-w-full + scroll: con seis pestañas, en un teléfono "Cartera" y
              "Patrimonio" quedaban fuera del viewport sin forma de llegar. */}
          <div className="flex max-w-full gap-1 overflow-x-auto rounded-lg border border-border bg-surface p-1">
            {tabs.map((item) => (
              <button
                key={item.key}
                type="button"
                onClick={() => setTab(item.key)}
                className={`whitespace-nowrap rounded-md px-3 py-1.5 text-sm transition-colors ${
                  tab === item.key ? 'bg-accent font-medium text-on-accent' : 'text-muted hover:text-ink'
                }`}
              >
                {item.label}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {/* Cartera y patrimonio no se parten por unidad: no hay filtro que mentir. */}
            {tab !== 'cartera' && tab !== 'patrimonio' ? (
              <DimensionFilterSelects value={dimensions} onChange={setDimensions} />
            ) : null}
          {tab !== 'balance' ? (
            <>
              <select
                value={period}
                onChange={(event) => setPeriod(event.target.value)}
                className="rounded border border-border bg-surface px-3 py-1.5 text-sm"
                aria-label="Periodo"
              >
                <option value="current">Este mes</option>
                <option value="prev">Mes anterior</option>
                <option value="year">Este año</option>
                <option value="custom">Rango personalizado</option>
              </select>
              {period !== 'custom' ? (
                <span className="figures text-xs text-muted" aria-label="Rango del periodo">
                  {rangeLabel(start, end)}
                </span>
              ) : null}
              {period === 'custom' ? (
                <div className="flex items-center gap-1.5 text-xs text-muted">
                  <span>Del</span>
                  <DateInput
                    aria-label="Desde"
                    value={customRange.start}
                    max={customRange.end}
                    onChange={(event) =>
                      setCustomRange({ ...customRange, start: event.target.value })
                    }
                    className="rounded border border-border bg-surface px-2 py-1.5 text-sm text-ink"
                  />
                  <span>al</span>
                  <DateInput
                    aria-label="Hasta"
                    value={customRange.end}
                    min={customRange.start}
                    onChange={(event) =>
                      setCustomRange({ ...customRange, end: event.target.value })
                    }
                    className="rounded border border-border bg-surface px-2 py-1.5 text-sm text-ink"
                  />
                </div>
              ) : null}
            </>
          ) : null}
          </div>
        </div>
      </PageHeader>

      {tab === 'pl' && profitLossQuery.data ? (
        <Card className="max-w-2xl space-y-6">
          {comparable ? (
            <p className="text-xs text-muted">
              <span className="figures">{rangeLabel(start, end)}</span> comparado con{' '}
              <span className="figures">{rangeLabel(previousRange.start, previousRange.end)}</span>.
            </p>
          ) : (
            <p className="rounded-md bg-surface-2 px-2 py-1 text-xs text-ink-soft">
              Sin comparativo: empezaste en Atlas Financials el {formatDayMonthYear(trackingStart as string)} y el
              periodo anterior es de antes.
            </p>
          )}
          <ReportSection
            title="Ingresos"
            lines={profitLossQuery.data.revenue}
            total={profitLossQuery.data.total_revenue}
            totalLabel="Total de ingresos"
            previous={previousByCode?.revenue}
            previousTotal={comparable ? previousProfitLossQuery.data?.total_revenue : undefined}
            zeroLabel="sin ventas"
          />
          <ExcludedRevenueNote
            total={profitLossQuery.data.total_excluded ?? 0}
            incomesCount={profitLossQuery.data.excluded_incomes_count ?? 0}
            incomesTotal={Number(profitLossQuery.data.excluded_incomes_total ?? 0)}
            start={start}
            end={end}
            includeExcluded={includeExcluded}
            onToggle={() => setIncludeExcluded(!includeExcluded)}
          />
          <ReportSection
            title="Gastos"
            lines={profitLossQuery.data.expenses}
            total={profitLossQuery.data.total_expenses}
            totalLabel="Total de gastos"
            previous={previousByCode?.expenses}
            previousTotal={comparable ? previousProfitLossQuery.data?.total_expenses : undefined}
            goodWhenUp={false}
            zeroLabel="sin gastos"
          />
          <div className="flex items-center justify-between rounded-lg bg-accent-soft px-4 py-3">
            <span className="font-display font-semibold">
              {profitLossQuery.data.net_profit >= 0 ? 'Ganancia del periodo' : 'Pérdida del periodo'}
            </span>
            <Money
              value={profitLossQuery.data.net_profit}
              size="lg"
              tone={profitLossQuery.data.net_profit >= 0 ? 'pos' : 'neg'}
            />
          </div>
        </Card>
      ) : null}

      {tab === 'balance' && balanceQuery.data ? (
        <Card className="max-w-2xl space-y-6">
          <ReportSection
            title="Lo que tienes (activos)"
            lines={balanceQuery.data.assets}
            total={balanceQuery.data.total_assets}
            totalLabel="Total activos"
          />
          <ReportSection
            title="Lo que debes (pasivos)"
            lines={balanceQuery.data.liabilities}
            total={balanceQuery.data.total_liabilities}
            totalLabel="Total pasivos"
          />
          <ReportSection
            title="Tu capital"
            lines={balanceQuery.data.equity}
            total={balanceQuery.data.total_equity}
            totalLabel="Total capital"
          />
          <p className="text-xs text-muted">
            {balanceQuery.data.balanced
              ? 'El balance cuadra: activos = pasivos + capital.'
              : 'Atención: el balance no cuadra. Contacta a soporte.'}
          </p>
        </Card>
      ) : null}

      {tab === 'iva' && vatQuery.data ? (
        <Card className="max-w-2xl">
          <div className="divide-y divide-border text-sm">
            <div className="flex items-center justify-between py-3">
              <span>IVA que cobraste a tus clientes</span>
              <Money value={vatQuery.data.vat_charged} />
            </div>
            <div className="flex items-center justify-between py-3">
              <span>− IVA que pagaste a proveedores</span>
              <Money value={vatQuery.data.vat_creditable} />
            </div>
            <div className="flex items-center justify-between py-3 font-semibold">
              <span>
                {vatQuery.data.in_favor > 0 ? 'IVA a favor' : 'IVA a pagar'}
              </span>
              <Money
                value={vatQuery.data.in_favor > 0 ? vatQuery.data.in_favor : vatQuery.data.to_pay}
                size="lg"
                tone={vatQuery.data.in_favor > 0 ? 'pos' : 'ink'}
              />
            </div>
          </div>
          <div className="mt-4 rounded-lg bg-surface-2 p-3 text-xs text-muted">
            <p className="font-medium text-ink">Todavía no se declara</p>
            <p className="mt-1">
              En México el IVA se causa al cobrar y al pagar, no al facturar. Estos montos
              esperan a que el dinero se mueva:
            </p>
            <div className="mt-2 flex flex-wrap gap-x-6 gap-y-1">
              <span>
                Por cobrar:{' '}
                <span className="figures text-ink">
                  {formatMoney(vatQuery.data.vat_pending_collection)}
                </span>
              </span>
              <span>
                Por pagar:{' '}
                <span className="figures text-ink">
                  {formatMoney(vatQuery.data.vat_pending_payment)}
                </span>
              </span>
            </div>
          </div>
          <VatDetails report={vatQuery.data} start={start} end={end} />
        </Card>
      ) : null}

      {tab === 'flow' && flowQuery.data ? (
        <Card className="max-w-2xl">
          <div className="divide-y divide-border text-sm">
            <div className="flex items-center justify-between py-3">
              <span>Dinero al inicio del periodo</span>
              <Money value={flowQuery.data.opening_cash} />
            </div>
            {flowQuery.data.opening_in_period ? (
              <div className="flex items-center justify-between py-3">
                <span>
                  + Saldos iniciales
                  <span className="block text-xs text-muted">
                    Entran el día del corte
                    {flowQuery.data.opening_date ? ` (${formatDate(flowQuery.data.opening_date)})` : ''}, dentro
                    del periodo.
                  </span>
                </span>
                <Money value={flowQuery.data.opening_in_period} />
              </div>
            ) : null}
            <div className="flex items-center justify-between py-3">
              <span>+ Entradas</span>
              <Money value={flowQuery.data.inflows} tone="pos" />
            </div>
            <div className="flex items-center justify-between py-3">
              <span>− Salidas</span>
              <Money value={flowQuery.data.outflows} tone="neg" />
            </div>
            {flowQuery.data.equity_adjustments ? (
              <div className="flex items-center justify-between py-3">
                <span>
                  ± Ajustes contra patrimonio
                  <span className="block text-xs text-muted">
                    Diferencias de la apertura regularizadas por la contadora: no son entradas ni salidas.
                  </span>
                </span>
                <Money value={flowQuery.data.equity_adjustments} />
              </div>
            ) : null}
            <div className="flex items-center justify-between py-3 font-semibold">
              <span>Dinero al cierre</span>
              <Money value={flowQuery.data.closing_cash} size="lg" />
            </div>
          </div>
        </Card>
      ) : null}

      {tab === 'ventas' && salesQuery.data ? <SalesByMethodTable report={salesQuery.data} /> : null}

      {tab === 'cartera' && agingQuery.data ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            {[
              { key: 'receivable' as const, label: 'Quién me debe' },
              { key: 'payable' as const, label: 'A quién le debo' },
            ].map((option) => (
              <button
                key={option.key}
                type="button"
                onClick={() => setAgingKind(option.key)}
                className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                  agingKind === option.key
                    ? 'bg-accent text-on-accent'
                    : 'border border-border bg-surface text-muted hover:text-ink'
                }`}
              >
                {option.label}
              </button>
            ))}
          </div>

          <div className="grid gap-4 lg:grid-cols-5">
            {/* La métrica estrella: cuánto tarda tu dinero. Con comparación,
                porque un número solo no dice si vas mejor o peor. */}
            <Card className="lg:col-span-3">
              <p className="text-xs uppercase tracking-wider text-muted">
                {agingKind === 'receivable' ? 'Te pagan en' : 'Pagas en'}
              </p>
              <div className="mt-1 flex flex-wrap items-baseline gap-3">
                <p className="figures text-4xl font-semibold tracking-tight">
                  {agingQuery.data.average_days}
                  <span className="ml-1.5 text-base font-normal text-muted">días</span>
                </p>
                <DsoDelta
                  current={agingQuery.data.average_days}
                  previous={agingQuery.data.previous_average_days}
                  kind={agingKind}
                  comparison={agingQuery.data.comparison}
                />
              </div>
              <p className="mt-1.5 text-xs text-muted">
                Antigüedad promedio ponderada por saldo, comparada con hace 30 días.
              </p>
            </Card>
            <Card>
              <p className="text-xs uppercase tracking-wider text-muted">Saldo total</p>
              <Money value={agingQuery.data.total} size="lg" />
            </Card>
            <Card>
              <p className="text-xs uppercase tracking-wider text-muted">Vencido</p>
              <Money
                value={agingQuery.data.overdue}
                size="lg"
                tone={Number(agingQuery.data.overdue) > 0 ? 'neg' : 'ink'}
              />
            </Card>
          </div>

          {agingQuery.data.contacts.length === 0 ? (
            <Card>
              <p className="text-sm text-muted">
                {agingKind === 'receivable'
                  ? 'Nadie te debe nada por ahora.'
                  : 'No tienes cuentas por pagar abiertas.'}
              </p>
            </Card>
          ) : (
            <Table
              headers={[
                agingKind === 'receivable' ? 'Cliente' : 'Proveedor',
                ...agingQuery.data.buckets.map((bucket) => (
                  <span key={bucket} className="block text-right">
                    {bucket === 'Por vencer' ? bucket : `${bucket} días`}
                  </span>
                )),
                <span key="t" className="block text-right">
                  Total
                </span>,
              ]}
              secondary={[2, 3, 4]}
            >
              {agingQuery.data.contacts.map((contact) => (
                <tr key={contact.contact_id} className="hover:bg-surface-2/50">
                  <td className="px-4 py-2.5 font-medium">{contact.name}</td>
                  {agingQuery.data!.buckets.map((bucket) => {
                    const amount = Number(contact[bucket] ?? 0)
                    return (
                      <td key={bucket} className="figures px-4 py-2.5 text-right">
                        {amount > 0 ? (
                          <span className={bucket === '+90' ? 'text-neg' : undefined}>
                            {formatMoney(amount)}
                          </span>
                        ) : (
                          <span className="text-muted">—</span>
                        )}
                      </td>
                    )
                  })}
                  <td className="px-4 py-2.5 text-right">
                    <Money value={contact.total} />
                  </td>
                </tr>
              ))}
              <tr className="border-t-2 border-ink/70 font-semibold">
                <td className="px-4 py-2.5">Total</td>
                {agingQuery.data.buckets.map((bucket) => (
                  <td key={bucket} className="figures px-4 py-2.5 text-right">
                    {formatMoney(agingQuery.data!.totals[bucket] ?? 0)}
                  </td>
                ))}
                <td className="px-4 py-2.5 text-right">
                  <Money value={agingQuery.data.total} />
                </td>
              </tr>
            </Table>
          )}
        </div>
      ) : null}

      {tab === 'patrimonio' && netWorthQuery.data ? (
        <div className="space-y-4">
          <Card>
            <p className="text-xs uppercase tracking-wider text-muted">Patrimonio neto</p>
            <div className="mt-1 flex flex-wrap items-baseline gap-4">
              <Money value={netWorthQuery.data.net_worth} size="xl" />
              <DeltaSinceLastMonth
                value={netWorthQuery.data.change_vs_previous_month}
                comparison={netWorthQuery.data.comparison}
              />
            </div>
            <p className="mt-2 text-sm text-muted">
              Lo que tienes menos lo que debes. Sale del mismo libro que el Balance general.
            </p>
          </Card>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <ReportSection
                title="Lo que tienes"
                lines={netWorthQuery.data.assets}
                total={netWorthQuery.data.total_assets}
                totalLabel="Total de activos"
              />
            </Card>
            <Card>
              <ReportSection
                title="Lo que debes"
                lines={netWorthQuery.data.liabilities}
                total={netWorthQuery.data.total_liabilities}
                totalLabel="Total de deudas"
              />
            </Card>
          </div>

          <Card>
            <h3 className="mb-3 text-xs font-medium uppercase tracking-wide text-muted">
              Cómo ha evolucionado
            </h3>
            <div style={{ height: 260 }}>
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart accessibilityLayer={false} data={netWorthQuery.data.series}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--color-border)" vertical={false} />
                  <XAxis
                    dataKey="month"
                    tickFormatter={(value: string) => formatMonth(value)}
                    tick={{ fontSize: 11 }}
                    stroke="var(--color-muted)"
                  />
                  <YAxis
                    tickFormatter={(value: number) => formatCompact(value)}
                    tick={{ fontSize: 11 }}
                    stroke="var(--color-muted)"
                    width={64}
                  />
                  <Tooltip
                    formatter={(value) => formatMoney(Number(value))}
                    labelFormatter={(label) => formatMonth(String(label))}
                    contentStyle={{
                      background: 'var(--color-surface)',
                      border: '1px solid var(--color-border)',
                      borderRadius: 8,
                      fontSize: 12,
                    }}
                  />
                  <Area
                    type="monotone"
                    dataKey="net_worth"
                    name="Patrimonio"
                    stroke="var(--color-accent)"
                    fill="var(--color-accent)"
                    fillOpacity={0.14}
                    strokeWidth={2}
                    isAnimationActive={false}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </Card>
        </div>
      ) : null}
    </div>
  )
}


/** R2·HU-05: retenciones del periodo y la base por tratamiento de IVA. "Sin
 *  clasificar" no es un tratamiento: es lo que contabilidad aún no revisa. */
function VatDetails({ report, start, end }: { report: VatReport; start: string; end: string }) {
  const sides = [
    { key: 'expenses' as const, title: 'Gastos pagados', path: '/gastos' },
    { key: 'income' as const, title: 'Ingresos cobrados', path: '/ingresos' },
  ]
  const unclassified = (key: 'expenses' | 'income') =>
    report.by_treatment[key].find((row) => row.treatment === 'UNCLASSIFIED')?.operations ?? 0
  return (
    <div className="mt-6 space-y-5 text-sm">
      {report.unclassified_count > 0 ? (
        <div className="rounded-lg border border-warn/40 bg-warn/10 px-3 py-2.5">
          <p className="font-medium">
            {report.unclassified_count} operaci{report.unclassified_count === 1 ? 'ón' : 'ones'} sin IVA
            sin clasificar en este periodo.
          </p>
          <p className="mt-1 text-muted">
            Tasa 0, exento y no objeto se declaran distinto. Contabilidad decide cuál es cada una; se
            corrige desde el detalle de la operación sin cancelarla.{' '}
            {sides
              .filter((side) => unclassified(side.key) > 0)
              .map((side, index) => (
                <span key={side.key}>
                  {index > 0 ? ' · ' : ''}
                  <Link
                    to={`${side.path}?iva=UNCLASSIFIED&desde=${start}&hasta=${end}`}
                    className="font-medium text-accent underline-offset-2 hover:underline"
                  >
                    Ver {side.key === 'expenses' ? 'gastos' : 'ingresos'} ({unclassified(side.key)})
                  </Link>
                </span>
              ))}
          </p>
        </div>
      ) : null}

      <div>
        <h3 className="text-xs font-medium uppercase tracking-wide text-muted">Retenciones a proveedores</h3>
        <div className="mt-2 divide-y divide-border">
          <div className="flex items-center justify-between py-2">
            <span>ISR retenido</span>
            <Money value={report.isr_withheld} />
          </div>
          <div className="flex items-center justify-between py-2">
            <span>IVA retenido</span>
            <Money value={report.vat_withheld} />
          </div>
        </div>
        <p className="mt-1 text-xs text-muted">Se enteran al SAT; no se le pagaron al proveedor.</p>
      </div>

      {sides.map((side) =>
        report.by_treatment[side.key].length > 0 ? (
          <div key={side.key}>
            <h3 className="text-xs font-medium uppercase tracking-wide text-muted">{side.title}, por IVA</h3>
            <table className="mt-2 w-full">
              <thead>
                <tr className="text-left text-[11px] uppercase tracking-wider text-muted">
                  <th className="py-1.5 font-medium">Tratamiento</th>
                  <th className="py-1.5 text-right font-medium">Operaciones</th>
                  <th className="py-1.5 text-right font-medium">Base</th>
                  <th className="py-1.5 text-right font-medium">IVA</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {report.by_treatment[side.key].map((row) => (
                  <tr key={`${row.treatment}-${row.rate}`}>
                    <td className={`py-2 ${row.treatment === 'UNCLASSIFIED' ? 'text-warn' : ''}`}>
                      {TREATMENT_LABELS[row.treatment]}
                      {row.treatment === 'TAXED' ? ` ${Math.round(Number(row.rate) * 100)}%` : ''}
                    </td>
                    <td className="figures py-2 text-right">{row.operations}</td>
                    <td className="figures py-2 text-right">{formatMoney(row.base)}</td>
                    <td className="figures py-2 text-right">{formatMoney(row.tax)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null,
      )}
      <p className="text-xs text-muted">
        Base de lo pagado y cobrado de contado en el periodo. Los abonos a cuentas por pagar y por
        cobrar entran en el IVA de arriba, no en este desglose.
      </p>
    </div>
  )
}

/** Columnas que siempre se ven; las demás sólo si tienen algo en el periodo. */
const ALWAYS_SHOWN = new Set(['cash', 'debit_card', 'credit_card', 'transfer'])

/** L4-9: ventas cobradas por unidad y forma de cobro. Débito y crédito pasan por
 *  el mismo procesador (NetPay); aquí se separan por la forma de cobro. */
function SalesByMethodTable({ report }: { report: SalesByMethod }) {
  const columns = report.columns.filter(
    (column) => ALWAYS_SHOWN.has(column.key) || Number(report.totals[column.key] ?? 0) !== 0,
  )
  if (!report.units.length) {
    return (
      <Card>
        <p className="text-sm text-muted">No hay ventas cobradas en este periodo.</p>
      </Card>
    )
  }
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted">
        Ingresos cobrados por fecha del ingreso. Débito y crédito llegan al mismo procesador y se liquidan juntos: el
        saldo del procesador no cambia. «Tarjeta sin distinguir» es lo importado de Toronja antes del 10-dic.
      </p>
      <Table
        headers={[
          'Unidad',
          ...columns.map((column) => (
            <span key={column.key} className="block text-right">
              {column.label}
            </span>
          )),
          <span key="t" className="block text-right">
            Total
          </span>,
        ]}
      >
        {report.units.map((unit) => (
          <tr key={unit.business_unit_id ?? 'sin-unidad'} className="hover:bg-surface-2/50">
            <td className="px-4 py-2.5 font-medium">{unit.name}</td>
            {columns.map((column) => {
              const amount = Number(unit[column.key] ?? 0)
              return (
                <td key={column.key} className="figures px-4 py-2.5 text-right">
                  {amount !== 0 ? formatMoney(amount) : <span className="text-muted">—</span>}
                </td>
              )
            })}
            <td className="px-4 py-2.5 text-right">
              <Money value={unit.total} />
            </td>
          </tr>
        ))}
        <tr className="border-t-2 border-ink/70 font-semibold">
          <td className="px-4 py-2.5">Total</td>
          {columns.map((column) => (
            <td key={column.key} className="figures px-4 py-2.5 text-right">
              {formatMoney(report.totals[column.key] ?? 0)}
            </td>
          ))}
          <td className="px-4 py-2.5 text-right">
            <Money value={report.totals.total} />
          </td>
        </tr>
      </Table>
    </div>
  )
}
