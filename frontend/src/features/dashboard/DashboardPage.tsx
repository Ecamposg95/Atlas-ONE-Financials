/** Inicio «Tablero del día»: lo que pide atención hoy, cuánto dinero hay, qué
 *  hay que pagar esta semana, cómo van las sucursales y las ventas del año contra el anterior. Los filtros
 *  de unidad, contribuyente, semana y periodo viven en la URL: el tablero se comparte.
 *  HU-10.a: el periodo mueve sólo las cifras de periodo (resultados y sucursales);
 *  dinero, semana y pendientes son siempre de hoy. */

import { useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { api, errorMessage } from '@/api/client'
import { DimensionFilterSelects, dimensionParams, type DimensionValues } from '@/components/ui/DimensionFields'
import { useDimensions } from '@/lib/hooks'
import type { DashboardSummary, DashboardToday } from '@/types/api'
import { AttentionPanel } from './AttentionPanel'
import { BranchesPanel } from './BranchesPanel'
import { MoneyPanel } from './MoneyPanel'
import { periodParams, readPeriod } from './period'
import { PeriodResultsPanel, PeriodResultsSkeleton, PeriodSelector } from './PeriodPanel'
import { SalesByMonthChart } from './SalesByMonthChart'
import { BranchesSkeleton, MoneySkeleton, WeekSkeleton } from './Skeletons'
import { WeekPayablesPanel } from './WeekPayablesPanel'
import { DateInput } from '@/components/ui/DateInput'

function weekLabel(start: string, end: string): string {
  const fmt = (iso: string) => {
    const [year, month, day] = iso.split('-').map(Number)
    return new Date(year, month - 1, day).toLocaleDateString('es-MX', { day: 'numeric', month: 'short' })
  }
  return `${fmt(start)} – ${fmt(end)}`
}

export function DashboardPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const { hasUnits } = useDimensions()

  const dimensions: DimensionValues = {
    business_unit_id: searchParams.get('unidad') ?? '',
    fiscal_entity_id: searchParams.get('contribuyente') ?? '',
  }
  const weekOf = searchParams.get('semana') ?? ''
  const year = Number(searchParams.get('anio')) || new Date().getFullYear()

  const update = (changes: Record<string, string>) => {
    const params = new URLSearchParams(searchParams)
    for (const [key, value] of Object.entries(changes)) {
      if (value) params.set(key, value)
      else params.delete(key)
    }
    setSearchParams(params, { replace: true })
  }
  const setDimensions = (next: Partial<DimensionValues>) => {
    const merged = { ...dimensions, ...next }
    update({ unidad: merged.business_unit_id, contribuyente: merged.fiscal_entity_id })
  }

  const dims = dimensionParams(dimensions)
  const selection = readPeriod(searchParams)
  // Un rango a medio capturar sigue mostrando el último periodo completo.
  const period = periodParams(selection) ?? {}
  const { data, isLoading, isError } = useQuery({
    queryKey: ['dashboard', 'today', dims, weekOf, period],
    queryFn: async () =>
      (await api.get<DashboardToday>('/dashboard/today', { params: { ...dims, ...period, ...(weekOf ? { week_of: weekOf } : {}) } }))
        .data,
    placeholderData: (previous) => previous,
  })
  const summaryQuery = useQuery({
    queryKey: ['dashboard', 'summary', dims, period],
    queryFn: async () => (await api.get<DashboardSummary>('/dashboard/summary', { params: { ...dims, ...period } })).data,
    placeholderData: (previous) => previous,
    retry: false,
  })

  return (
    <div className="space-y-3">
      {/* Saludo y pendientes del día: pagos, autorizaciones, cajas, IVA y cierres. */}
      <AttentionPanel approvals={data?.approvals} />

      {/* Una sola barra: unidad · contribuyente · semana (lo de hoy) y el periodo
          (resultados y sucursales). Sólo lo que la empresa tiene. */}
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 py-1">
      <div className="flex flex-wrap items-center gap-2">
        <DimensionFilterSelects value={dimensions} onChange={setDimensions} />
        <label className="flex items-center gap-2 text-xs text-muted">
          <span>Semana</span>
          <DateInput
            aria-label="Semana"
            value={weekOf}
            onChange={(event) => update({ semana: event.target.value })}
            className="figures rounded-lg border border-border bg-surface px-2 py-1.5 text-sm text-ink"
          />
          {data ? <span className="figures hidden sm:inline">{weekLabel(data.week.start, data.week.end)}</span> : null}
        </label>
        {weekOf ? (
          <button type="button" className="text-xs text-accent hover:underline" onClick={() => update({ semana: '' })}>
            Hoy
          </button>
        ) : null}
      </div>

      {/* Periodo: mueve resultados y sucursales; lo de hoy no. */}
      <PeriodSelector selection={selection} resolved={summaryQuery.data?.period} onChange={update} />
      </div>

      {isError ? (
        <div className="panel px-4 py-6 text-center text-sm text-muted">No se pudo cargar el tablero. Intenta de nuevo en un momento.</div>
      ) : null}

      <div className="grid gap-3 lg:grid-cols-[300px_1.1fr_1.2fr]">
        {isLoading || !data ? (
          <>
            <MoneySkeleton />
            <WeekSkeleton />
            <BranchesSkeleton />
          </>
        ) : (
          <>
            <MoneyPanel money={data.money} />
            <WeekPayablesPanel week={data.week} />
            <BranchesPanel branches={data.branches} hasUnits={hasUnits} />
          </>
        )}
      </div>

      {summaryQuery.isError ? (
        <div className="panel px-4 py-4 text-sm text-neg">{errorMessage(summaryQuery.error)}</div>
      ) : summaryQuery.data ? (
        <PeriodResultsPanel summary={summaryQuery.data} />
      ) : (
        <PeriodResultsSkeleton />
      )}

      <SalesByMonthChart year={year} onYearChange={(next) => update({ anio: String(next) })} params={dims} />
    </div>
  )
}
