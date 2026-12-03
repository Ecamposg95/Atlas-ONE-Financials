import { Fragment, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { api, errorMessage } from '@/api/client'
import { AccountFieldCell } from '@/features/accounting/AccountFieldCell'
import { AccountForm } from '@/features/accounting/AccountForm'
import { JournalDiary } from '@/features/accounting/JournalDiary'
import { JournalEntryForm } from '@/features/accounting/JournalEntryForm'
import { PeriodsPanel } from '@/features/accounting/PeriodsPanel'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { PageHeader } from '@/components/ui/PageHeader'
import { Segmented } from '@/components/ui/Segmented'
import { Table } from '@/components/ui/Table'
import { formatMoney } from '@/lib/format'
import { PERIOD_OPTIONS, periodContaining, rangeForPeriod, type PeriodKey } from '@/lib/periods'
import type { JournalEntry, LedgerAccount, Page, SatCode, TrialBalanceRow } from '@/types/api'
import { toast } from '@/stores/toastStore'

type Tab = 'diario' | 'balanza' | 'catalogo' | 'periodos'

const TABS: { key: Tab; label: string }[] = [
  { key: 'diario', label: 'Libro diario' },
  { key: 'balanza', label: 'Balanza' },
  { key: 'catalogo', label: 'Catálogo de cuentas' },
  { key: 'periodos', label: 'Cierre de periodo' },
]

const ACCOUNT_TYPE_LABELS: Record<string, string> = {
  ASSET: 'Activo',
  LIABILITY: 'Pasivo',
  EQUITY: 'Capital',
  REVENUE: 'Ingresos',
  EXPENSE: 'Gastos',
}

const TYPE_ORDER = ['ASSET', 'LIABILITY', 'EQUITY', 'REVENUE', 'EXPENSE']

export function AccountingPage() {
  // La pestaña vive en la URL: se puede compartir y sobrevive a recargar.
  const [searchParams, setSearchParams] = useSearchParams()
  const requested = searchParams.get('vista') as Tab | null
  const tab: Tab = TABS.some((item) => item.key === requested) ? requested! : 'diario'
  const setTab = (next: Tab) => setSearchParams(next === 'diario' ? {} : { vista: next })

  const [period, setPeriod] = useState<PeriodKey>('current')
  const [offset, setOffset] = useState(0)
  const range = rangeForPeriod(period)

  // ?nueva=poliza abre el formulario (lo usa la paleta de comandos).
  const newEntryOpen = searchParams.get('nueva') === 'poliza'
  function setNewEntryOpen(open: boolean) {
    const params = new URLSearchParams(searchParams)
    if (open) params.set('nueva', 'poliza')
    else params.delete('nueva')
    setSearchParams(params, { replace: true })
  }
  const accountsQuery = useQuery({
    queryKey: ['accounting', 'accounts'],
    queryFn: async () => (await api.get<LedgerAccount[]>('/accounting/accounts')).data,
  })
  const queryClient = useQueryClient()
  const [newAccountOpen, setNewAccountOpen] = useState(false)
  const [showInactive, setShowInactive] = useState(false)
  const toggleActive = useMutation({
    mutationFn: async (account: LedgerAccount) =>
      (await api.patch<LedgerAccount>(`/accounting/accounts/${account.id}`, { active: !account.active })).data,
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['accounting', 'accounts'] }),
    onError: (err) => toast(errorMessage(err), 'neg'),
  })
  const majors = useMemo(() => (accountsQuery.data ?? []).filter((account) => !account.parent_id), [accountsQuery.data])
  const catalogRows = useMemo(
    () => (accountsQuery.data ?? []).filter((account) => showInactive || account.active),
    [accountsQuery.data, showInactive],
  )
  const satCodesQuery = useQuery({
    queryKey: ['accounting', 'sat-codes'],
    queryFn: async () => (await api.get<SatCode[]>('/accounting/sat/codes')).data,
    enabled: tab === 'catalogo',
    staleTime: Infinity,
  })
  const satName = useMemo(() => {
    const map = new Map((satCodesQuery.data ?? []).map((item) => [item.code, item.name]))
    return (code: string | null) => (code ? (map.get(code) ?? '') : '')
  }, [satCodesQuery.data])
  const entriesQuery = useQuery({
    queryKey: ['accounting', 'entries', period, offset],
    queryFn: async () =>
      (await api.get<Page<JournalEntry>>('/accounting/journal-entries', { params: { ...range, offset } })).data,
    enabled: tab === 'diario',
  })

  // Abre una póliza en el diario. Si ya está en la página visible sólo se
  // selecciona (periodo y página se quedan); si no, se cambia al periodo que la
  // contiene, o a todo el libro cuando no se sabe su fecha (la original de un
  // reverso). Si aun así no cae en la primera página, el diario la trae por id.
  function showEntry(id: string, dateIso: string | null) {
    if (entriesQuery.data?.items.some((entry) => entry.id === id)) {
      const params = new URLSearchParams(searchParams)
      params.set('poliza', id)
      params.delete('vista')
      setSearchParams(params, { replace: true })
      return
    }
    setPeriod(dateIso ? periodContaining(dateIso) : 'all')
    setOffset(0)
    setSearchParams({ poliza: id }, { replace: true })
  }
  function selectCreated(entry: JournalEntry) {
    showEntry(entry.id, entry.date)
  }

  const trialQuery = useQuery({
    queryKey: ['accounting', 'trial', period],
    queryFn: async () =>
      (
        await api.get<{ rows: TrialBalanceRow[]; total_debit: number; total_credit: number }>(
          '/accounting/trial-balance',
          { params: range.end ? { as_of: range.end } : {} },
        )
      ).data,
    enabled: tab === 'balanza',
  })

  const accountLabel = useMemo(() => {
    const map = new Map(
      (accountsQuery.data ?? []).map((account) => [account.id, `${account.code} ${account.name}`]),
    )
    return (id: string) => map.get(id) ?? id
  }, [accountsQuery.data])

  const trialGroups = useMemo(() => {
    const rows = trialQuery.data?.rows ?? []
    return TYPE_ORDER.map((type) => ({
      type,
      label: ACCOUNT_TYPE_LABELS[type] ?? type,
      rows: rows.filter((row) => row.type === type),
    })).filter((group) => group.rows.length > 0)
  }, [trialQuery.data])

  function changePeriod(next: PeriodKey) {
    setPeriod(next)
    setOffset(0)
    if (searchParams.has('poliza')) {
      const params = new URLSearchParams(searchParams)
      params.delete('poliza')
      setSearchParams(params, { replace: true })
    }
  }

  const balanced =
    trialQuery.data != null && Number(trialQuery.data.total_debit) === Number(trialQuery.data.total_credit)

  return (
    <div>
      <PageHeader
        title="Contabilidad"
        description="La partida doble detrás de cada operación. Aquí sí hablamos de cargos y abonos."
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Segmented options={TABS} value={tab} onChange={setTab} />
          <div className="flex items-center gap-2">
            {tab !== 'catalogo' ? (
              <Segmented options={PERIOD_OPTIONS} value={period} onChange={changePeriod} size="sm" />
            ) : null}
            {tab === 'diario' ? (
              <Button onClick={() => setNewEntryOpen(true)}>Nueva póliza</Button>
            ) : null}
            {tab === 'catalogo' ? (
              <>
                <label className="flex items-center gap-1.5 text-xs text-muted">
                  <input type="checkbox" checked={showInactive} onChange={(e) => setShowInactive(e.target.checked)} />
                  Mostrar inactivas
                </label>
                <Button onClick={() => setNewAccountOpen(true)}>Nueva cuenta</Button>
              </>
            ) : null}
          </div>
        </div>
      </PageHeader>

      {tab === 'diario' ? (
        entriesQuery.isLoading ? (
          <div className="h-48 animate-pulse rounded-xl bg-surface-2" />
        ) : (entriesQuery.data?.items ?? []).length === 0 ? (
          <EmptyState
            title="Sin pólizas en este periodo"
            message="Cada ingreso, gasto, cobro o pago que registres genera aquí su asiento contable automáticamente. También puedes capturar una póliza de diario a mano."
            action={<Button onClick={() => setNewEntryOpen(true)}>Nueva póliza</Button>}
          />
        ) : (
          <JournalDiary
            page={entriesQuery.data!}
            onOffsetChange={setOffset}
            accountLabel={accountLabel}
            onReversed={selectCreated}
            onNavigate={showEntry}
          />
        )
      ) : null}

      {tab === 'balanza' ? (
        trialQuery.isLoading ? (
          <div className="h-48 animate-pulse rounded-xl bg-surface-2" />
        ) : trialGroups.length === 0 ? (
          <EmptyState title="Balanza vacía" message="Registra operaciones y la balanza se armará sola." />
        ) : (
          <Table
            headers={[
              'Cuenta',
              <span key="c" className="block text-right">
                Cargos
              </span>,
              <span key="a" className="block text-right">
                Abonos
              </span>,
              <span key="s" className="block text-right">
                Saldo
              </span>,
            ]}
          >
            {trialGroups.map((group) => {
              const debit = group.rows.reduce((sum, row) => sum + Number(row.debit), 0)
              const credit = group.rows.reduce((sum, row) => sum + Number(row.credit), 0)
              return (
                <Fragment key={group.type}>
                  <tr className="bg-surface-2/60">
                    <td className="px-4 py-2 text-[11px] font-semibold uppercase tracking-wider text-muted">
                      {group.label}
                    </td>
                    <td className="figures px-4 py-2 text-right text-xs text-muted">
                      {debit > 0 ? formatMoney(debit) : '—'}
                    </td>
                    <td className="figures px-4 py-2 text-right text-xs text-muted">
                      {credit > 0 ? formatMoney(credit) : '—'}
                    </td>
                    <td />
                  </tr>
                  {group.rows.map((row) => (
                    <tr key={row.code} className="hover:bg-surface-2/40">
                      <td className="px-4 py-2">
                        <span className="figures mr-2 text-xs text-muted">{row.code}</span>
                        {row.name}
                      </td>
                      {/* Columna vacía en vez de $0.00: la vista debe señalar dónde hay dinero. */}
                      <td className="figures px-4 py-2 text-right">
                        {Number(row.debit) > 0 ? formatMoney(row.debit) : <span className="text-muted">—</span>}
                      </td>
                      <td className="figures px-4 py-2 text-right">
                        {Number(row.credit) > 0 ? formatMoney(row.credit) : <span className="text-muted">—</span>}
                      </td>
                      <td className="figures px-4 py-2 text-right font-medium">{formatMoney(row.balance)}</td>
                    </tr>
                  ))}
                </Fragment>
              )
            })}
            <tr className="border-t-2 border-ink/70 font-semibold">
              <td className="px-4 py-2.5">
                Totales
                {balanced ? (
                  <span className="ml-2 text-xs font-medium text-pos">cargos = abonos ✓</span>
                ) : (
                  <span className="ml-2 text-xs font-medium text-neg">no cuadra</span>
                )}
              </td>
              <td className="figures px-4 py-2.5 text-right">
                {formatMoney(trialQuery.data?.total_debit ?? 0)}
              </td>
              <td className="figures px-4 py-2.5 text-right">
                {formatMoney(trialQuery.data?.total_credit ?? 0)}
              </td>
              <td />
            </tr>
          </Table>
        )
      ) : null}

      {tab === 'catalogo' ? (
        <>
          <Table headers={['Código', 'Cuenta', 'Tipo', 'Código SAT', 'Cuenta en CONTPAQi', '']} secondary={[3, 5]}>
            {catalogRows.map((account) => (
              <tr
                key={account.id}
                className={`${account.parent_id ? '' : 'bg-surface-2/40 font-medium'} ${account.active ? '' : 'text-muted'}`}
              >
                <td className="figures px-4 py-2">{account.code}</td>
                <td className={`px-4 py-1.5 ${account.parent_id ? 'pl-8' : ''}`}>
                  <AccountFieldCell account={account} field="name" placeholder="Nombre" />
                </td>
                {/* El tipo sólo en la cuenta mayor: repetirlo en cada hija es ruido. */}
                <td className="px-4 py-2 text-muted">
                  {account.parent_id ? '' : (ACCOUNT_TYPE_LABELS[account.type] ?? account.type)}
                </td>
                {/* El SAT clasifica todos los niveles; CONTPAQi sólo recibe movimientos. */}
                <td className="px-4 py-1.5">
                  <AccountFieldCell
                    account={account}
                    field="sat_code"
                    placeholder="Sin código SAT"
                    list="sat-codes"
                    caption={satName(account.sat_code)}
                  />
                </td>
                <td className="px-4 py-1.5">
                  {account.parent_id ? (
                    <AccountFieldCell account={account} field="contpaqi_code" placeholder="Sin equivalente" />
                  ) : null}
                </td>
                <td className="px-4 py-1.5 text-right">
                  {!account.active ? (
                    <Button variant="ghost" disabled={toggleActive.isPending} onClick={() => toggleActive.mutate(account)}>
                      Reactivar
                    </Button>
                  ) : account.parent_id && !account.system ? (
                    account.has_movements ? (
                      // Un botón deshabilitado no muestra su tooltip (pointer-events-none): se dice en texto.
                      <span className="text-xs text-muted">Con movimientos</span>
                    ) : (
                      <Button
                        variant="ghost"
                        disabled={toggleActive.isPending}
                        onClick={() => toggleActive.mutate(account)}
                      >
                        Desactivar
                      </Button>
                    )
                  ) : null}
                </td>
              </tr>
            ))}
          </Table>
          <datalist id="sat-codes">
            {(satCodesQuery.data ?? []).map((item) => (
              <option key={item.code} value={item.code}>
                {item.name}
              </option>
            ))}
          </datalist>
        </>
      ) : null}

      {tab === 'periodos' ? <PeriodsPanel onShowEntry={(id) => showEntry(id, null)} /> : null}

      <JournalEntryForm
        open={newEntryOpen}
        onClose={() => setNewEntryOpen(false)}
        accounts={accountsQuery.data ?? []}
        onCreated={selectCreated}
      />
      <AccountForm open={newAccountOpen} onClose={() => setNewAccountOpen(false)} majors={majors} />
    </div>
  )
}
