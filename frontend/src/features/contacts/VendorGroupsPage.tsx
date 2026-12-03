/** R2·HU-08.b: lo gastado con cada proveedor de un grupo ("Laboratorios de
 *  referencia") en un periodo y una sucursal. Una vista, no un módulo: cada
 *  renglón lleva a la lista de Gastos ya filtrada.
 *
 *  Las cifras las calcula el backend (`/vendor-groups/summary`): gastos más
 *  cuentas por pagar registradas, cada compra una sola vez. */

import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '@/api/client'
import { EmptyState } from '@/components/ui/EmptyState'
import { Money } from '@/components/ui/Money'
import { PageHeader } from '@/components/ui/PageHeader'
import { Table } from '@/components/ui/Table'
import { useVendorGroups } from '@/components/ui/VendorFilter'
import { formatDate, formatMoney, splitMoney } from '@/lib/format'
import { useDimensions } from '@/lib/hooks'
import { PERIOD_OPTIONS, rangeForPeriod, type PeriodKey } from '@/lib/periods'
import type { VendorGroupSummary } from '@/types/api'
import { DateInput } from '@/components/ui/DateInput'

const REFERENCE_LABS = 'Laboratorios de referencia'
const PRESETS = PERIOD_OPTIONS.filter((option) => option.key !== 'all')
const selectClass = 'rounded-lg border border-border bg-surface px-2 py-1.5 text-sm'

export function VendorGroupsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const { data: groups, isLoading: loadingGroups } = useVendorGroups()
  const { units, hasUnits } = useDimensions()
  const current = rangeForPeriod('current')
  const [start, setStart] = useState(searchParams.get('desde') ?? current.start ?? '')
  const [end, setEnd] = useState(searchParams.get('hasta') ?? current.end ?? '')
  const [unitId, setUnitId] = useState(searchParams.get('business_unit_id') ?? '')

  // El grupo vive en la URL: la vista de un grupo se comparte tal cual.
  const requested = searchParams.get('grupo') ?? ''
  const fallback =
    (groups ?? []).find((group) => group.name.toLowerCase() === REFERENCE_LABS.toLowerCase())?.name ??
    groups?.[0]?.name ??
    ''
  const group = requested || fallback
  const setGroup = (name: string) => {
    const params = new URLSearchParams(searchParams)
    params.set('grupo', name)
    setSearchParams(params, { replace: true })
  }

  const validRange = Boolean(start && end && start <= end)
  const { data, isLoading } = useQuery({
    queryKey: ['vendors', 'groups', 'summary', group, start, end, unitId],
    queryFn: async () =>
      (
        await api.get<VendorGroupSummary>('/vendor-groups/summary', {
          params: { group, start, end, ...(unitId ? { business_unit_id: unitId } : {}) },
        })
      ).data,
    enabled: Boolean(group) && validRange,
  })

  function applyPreset(key: PeriodKey) {
    const range = rangeForPeriod(key)
    setStart(range.start ?? '')
    setEnd(range.end ?? '')
  }
  const activePreset = PRESETS.find((option) => {
    const range = rangeForPeriod(option.key)
    return range.start === start && range.end === end
  })?.key

  /** La lista de Gastos con este mismo corte; sin proveedor, todo el grupo. */
  function expensesLink(vendorId?: string) {
    const params = new URLSearchParams()
    if (vendorId) params.append('proveedor', vendorId)
    else params.set('grupo', group)
    params.set('desde', start)
    params.set('hasta', end)
    if (unitId) params.set('business_unit_id', unitId)
    return `/gastos?${params.toString()}`
  }

  if (!loadingGroups && (groups ?? []).length === 0) {
    return (
      <div>
        <PageHeader title="Gastos por grupo" description="Lo gastado con cada proveedor de un grupo." />
        <EmptyState
          title="Aún no agrupas proveedores"
          message={`Abre un proveedor y escribe su grupo (por ejemplo, ${REFERENCE_LABS}). Aquí verás cuánto se le paga a cada uno por periodo y sucursal.`}
          action={
            <Link
              to="/proveedores"
              className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-on-accent hover:opacity-90"
            >
              Ir a Proveedores
            </Link>
          }
        />
      </div>
    )
  }

  const items = data?.items ?? []
  const hero = splitMoney(data?.totals.total ?? 0)

  return (
    <div>
      <PageHeader
        title={group || 'Gastos por grupo'}
        description="Lo gastado con cada proveedor del grupo: gastos y cuentas por pagar del periodo, cada compra contada una vez."
        actions={
          <Link
            to="/proveedores"
            className="rounded-lg border border-border bg-surface px-3 py-2 text-sm font-medium hover:bg-surface-2"
          >
            Proveedores
          </Link>
        }
      >
        <div className="flex flex-wrap items-center gap-2">
          {(groups ?? []).length > 1 ? (
            <select
              aria-label="Grupo"
              value={group}
              onChange={(event) => setGroup(event.target.value)}
              className={selectClass}
            >
              {(groups ?? []).map((item) => (
                <option key={item.name} value={item.name}>
                  {item.name}
                </option>
              ))}
            </select>
          ) : null}
          {PRESETS.map((option) => (
            <button
              key={option.key}
              type="button"
              onClick={() => applyPreset(option.key)}
              className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                activePreset === option.key
                  ? 'bg-accent text-on-accent'
                  : 'border border-border bg-surface text-muted hover:text-ink'
              }`}
            >
              {option.label}
            </button>
          ))}
          <div className="flex items-center gap-1.5 text-xs text-muted">
            <span>Del</span>
            <DateInput
              aria-label="Desde"
              value={start}
              onChange={(event) => setStart(event.target.value)}
              className="rounded-lg border border-border bg-surface px-2 py-1.5 text-sm text-ink"
            />
            <span>al</span>
            <DateInput
              aria-label="Hasta"
              value={end}
              onChange={(event) => setEnd(event.target.value)}
              className="rounded-lg border border-border bg-surface px-2 py-1.5 text-sm text-ink"
            />
          </div>
          {hasUnits ? (
            <select
              aria-label="Sucursal"
              value={unitId}
              onChange={(event) => setUnitId(event.target.value)}
              className={selectClass}
            >
              <option value="">Todas las sucursales</option>
              {units.map((unit) => (
                <option key={unit.id} value={unit.id}>
                  {unit.name}
                  {unit.active ? '' : ' (inactiva)'}
                </option>
              ))}
            </select>
          ) : null}
        </div>
        {!validRange ? <p className="mt-2 text-sm text-neg">Elige un periodo: la fecha inicial va antes que la final.</p> : null}
      </PageHeader>

      {isLoading || loadingGroups ? (
        <div className="h-48 animate-pulse rounded-xl bg-surface-2" />
      ) : data ? (
        <>
          <section className="panel mb-4 p-4" aria-label={`Total del grupo: ${formatMoney(data.totals.total)}`}>
            <h2 className="text-[13px] font-medium text-ink-soft">
              Total del {formatDate(data.start)} al {formatDate(data.end)}
              {data.business_unit_name ? ` · ${data.business_unit_name}` : ''}
            </h2>
            <div className="figure-hero mt-1 text-ink" aria-hidden>
              {hero.main}
              <span className="text-xl text-muted">{hero.cents}</span>
            </div>
            <p className="mt-1 text-xs text-muted">
              {data.totals.expenses_count} gastos y {data.totals.payables_count} cuentas por pagar ·{' '}
              <span className="figures">{formatMoney(data.totals.payables_balance)}</span> pendiente de pagar
            </p>
            <Link to={expensesLink()} className="mt-2 inline-block text-sm text-accent underline">
              Ver los gastos del grupo
            </Link>
          </section>

          {items.length === 0 ? (
            <EmptyState
              title="Sin proveedores en este grupo"
              message="Abre un proveedor y escribe este grupo para que aparezca aquí."
              action={
                <Link to="/proveedores" className="text-sm text-accent underline">
                  Ir a Proveedores
                </Link>
              }
            />
          ) : (
            <Table
              headers={['Proveedor', 'Gastos', 'Cuentas por pagar', 'Total', 'Pendiente de pagar']}
              secondary={[3, 5]}
              footer={
                <div className="flex justify-between border-t border-border px-4 py-2.5 text-sm">
                  <span className="text-muted">
                    {items.length} {items.length === 1 ? 'proveedor' : 'proveedores'}
                  </span>
                  <span className="figures font-medium">{formatMoney(data.totals.total)}</span>
                </div>
              }
            >
              {items.map((line) => (
                <tr key={line.vendor_id}>
                  <td className="px-4 py-2.5">
                    <Link to={expensesLink(line.vendor_id)} className="font-medium hover:underline">
                      {line.name}
                    </Link>
                    {line.active ? null : <span className="ml-1 text-xs text-muted">(dado de baja)</span>}
                  </td>
                  <td className="px-4 py-2.5">
                    <Money value={line.expenses_total} size="sm" tone={line.expenses_count ? 'ink' : 'muted'} />
                    <div className="text-xs text-muted">
                      {line.expenses_count} {line.expenses_count === 1 ? 'gasto' : 'gastos'}
                    </div>
                  </td>
                  <td className="px-4 py-2.5">
                    {line.payables_count ? (
                      <Link to={`/por-pagar?proveedor=${encodeURIComponent(line.vendor_id)}`} className="hover:underline">
                        <Money value={line.payables_total} size="sm" />
                      </Link>
                    ) : (
                      <Money value={line.payables_total} size="sm" tone="muted" />
                    )}
                  </td>
                  <td className="px-4 py-2.5">
                    <Money value={line.total} size="sm" />
                  </td>
                  <td className="px-4 py-2.5">
                    <Money value={line.payables_balance} size="sm" tone={Number(line.payables_balance) > 0 ? 'neg' : 'muted'} />
                  </td>
                </tr>
              ))}
            </Table>
          )}
        </>
      ) : null}
    </div>
  )
}
