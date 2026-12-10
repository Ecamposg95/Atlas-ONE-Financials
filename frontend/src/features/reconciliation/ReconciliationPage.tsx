import { useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { Money } from '@/components/ui/Money'
import { PageHeader } from '@/components/ui/PageHeader'
import { Card, Table } from '@/components/ui/Table'
import { RowCheckbox } from '@/components/ui/TableTools'
import { usePermissions } from '@/lib/permissions'
import { formatDate, formatMoney } from '@/lib/format'
import { useAccounts } from '@/lib/hooks'
import type {
  BankLine,
  BankSettlementPreview,
  FinancialAccount,
  BankPreviewRow,
  BankStatement,
  BankStatementDetail,
  BankStatementPreview,
  BankTransactionBrief,
  Page,
} from '@/types/api'
import { confirmDialog } from '@/stores/dialogStore'
import { FEE_TAX_OPTIONS, feeBreakdown, feeTaxOption } from '@/features/accounts/SettlementsModal'

const RECONCILABLE = ['BANK', 'PROCESSOR', 'OTHER']

const FIELD_LABELS: Record<string, string> = {
  date: 'Fecha',
  description: 'Concepto',
  reference: 'Referencia',
  amount: 'Importe con signo',
  deposit: 'Abonos',
  withdrawal: 'Cargos',
}

const STATUS: Record<string, { label: string; className: string }> = {
  OPEN: { label: 'En proceso', className: 'bg-warn/10 text-warn' },
  CLOSED: { label: 'Cerrada', className: 'bg-pos/10 text-pos' },
  CANCELLED: { label: 'Cancelada', className: 'bg-muted/10 text-muted' },
}

const LINE_STATUS: Record<string, { label: string; className: string }> = {
  PENDING: { label: 'Pendiente', className: 'bg-warn/10 text-warn' },
  MATCHED: { label: 'Conciliado', className: 'bg-pos/10 text-pos' },
  IGNORED: { label: 'No corresponde', className: 'bg-muted/10 text-muted' },
}

function Pill({ config }: { config: { label: string; className: string } }) {
  return (
    <span className={`inline-flex whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ${config.className}`}>
      {config.label}
    </span>
  )
}

function Signed({ value }: { value: string | number }) {
  return <Money value={value} size="sm" tone={Number(value) < 0 ? 'neg' : 'ink'} />
}

/** Conciliación bancaria: lista de estados de cuenta y, al abrir uno, sus renglones. */
export function ReconciliationPage() {
  // El estado de cuenta abierto viaja en la URL: se puede recargar y compartir.
  const [params, setParams] = useSearchParams()
  const selectedId = params.get('estado')
  const setSelectedId = (id: string | null) => setParams(id ? { estado: id } : {})
  const [uploading, setUploading] = useState(false)
  // Aviso del alta (renglones omitidos por estar ya cargados) para la vista del estado.
  const [importNotice, setImportNotice] = useState<string | null>(null)
  const { canWrite } = usePermissions()
  const { data: accounts, isLoading: accountsLoading } = useAccounts()
  const bankAccounts = (accounts ?? []).filter((a) => RECONCILABLE.includes(a.type) && a.active)

  const { data: statements, isLoading } = useQuery({
    queryKey: ['bank-statements', 'list'],
    queryFn: async () => (await api.get<Page<BankStatement>>('/bank-statements', { params: { limit: 100 } })).data,
  })

  if (selectedId) {
    return (
      <StatementView
        key={selectedId}
        id={selectedId}
        canWrite={canWrite}
        initialNotice={importNotice}
        onBack={() => {
          setImportNotice(null)
          setSelectedId(null)
        }}
      />
    )
  }

  return (
    <div>
      <PageHeader
        title="Conciliación"
        description="Compara el estado de cuenta del banco con lo que tienes registrado. Conciliar no mueve ningún saldo."
        actions={
          canWrite && bankAccounts.length > 0 ? (
            <Button onClick={() => setUploading(true)}>Subir estado de cuenta</Button>
          ) : null
        }
      />

      {isLoading || accountsLoading ? (
        <div className="h-48 animate-pulse rounded-xl bg-surface-2" />
      ) : bankAccounts.length === 0 ? (
        <EmptyState
          title="Sin cuentas de banco"
          message="Da de alta la cuenta de banco o el procesador de pagos que quieres conciliar."
          action={
            <Link to="/cuentas?nueva=1">
              <Button>Agregar cuenta</Button>
            </Link>
          }
        />
      ) : (statements?.items.length ?? 0) === 0 ? (
        <EmptyState
          title="Aún no has conciliado nada"
          message="Descarga el estado de cuenta de tu banco en Excel o CSV y súbelo aquí. Te propondremos qué renglón corresponde a qué movimiento."
          action={canWrite ? <Button onClick={() => setUploading(true)}>Subir estado de cuenta</Button> : undefined}
        />
      ) : (
        <Table headers={['Cuenta', 'Periodo', 'Renglones', 'Pendientes', 'Con diferencia', 'Estado', '']} secondary={[3, 5]}>
          {statements!.items.map((statement) => (
            <tr
              key={statement.id}
              className="cursor-pointer hover:bg-surface-2"
              onClick={() => setSelectedId(statement.id)}
            >
              <td className="px-4 py-3">
                <div className="font-medium">{statement.account_name ?? 'Cuenta'}</div>
                <div className="max-w-[220px] truncate text-xs text-muted">{statement.filename}</div>
              </td>
              <td className="whitespace-nowrap px-4 py-3 text-ink-soft">
                {formatDate(statement.period_start)} – {formatDate(statement.period_end)}
              </td>
              <td className="figures px-4 py-3">{statement.lines_count}</td>
              <td className={`figures px-4 py-3 ${statement.pending_count ? 'font-medium text-warn' : 'text-muted'}`}>
                {statement.pending_count}
              </td>
              <td className={`figures px-4 py-3 ${statement.differences_count ? 'font-medium text-neg' : 'text-muted'}`}>
                {statement.differences_count}
              </td>
              <td className="px-4 py-3">
                <Pill config={STATUS[statement.status] ?? STATUS.OPEN} />
              </td>
              <td className="px-4 py-3 text-right text-xs text-accent">Abrir</td>
            </tr>
          ))}
        </Table>
      )}

      {uploading ? (
        <UploadModal
          accounts={bankAccounts.map((a) => ({ value: a.id, label: a.name }))}
          onClose={() => setUploading(false)}
          onCreated={(id, skipped) => {
            setUploading(false)
            setImportNotice(skippedMessage(skipped))
            setSelectedId(id)
          }}
        />
      ) : null}
    </div>
  )
}

function skippedMessage(skipped: number | undefined): string | null {
  if (!skipped) return null
  return skipped === 1
    ? '1 movimiento ya estaba cargado en otro estado de cuenta y se omitió.'
    : `${skipped} movimientos ya estaban cargados en otro estado de cuenta y se omitieron.`
}

function DuplicateTag({ row }: { row: BankPreviewRow }) {
  if (!row.duplicate_of) return <span className="text-xs text-muted">Nueva</span>
  return (
    <span
      className="inline-flex whitespace-nowrap rounded-full bg-warn/10 px-2 py-0.5 text-xs font-medium text-warn"
      title={row.duplicate_of.filename}
    >
      Ya cargada ({formatDate(row.duplicate_of.period_start)} – {formatDate(row.duplicate_of.period_end)})
    </span>
  )
}

function UploadModal({
  accounts,
  onClose,
  onCreated,
}: {
  accounts: { value: string; label: string }[]
  onClose: () => void
  onCreated: (id: string, skipped: number | undefined) => void
}) {
  const queryClient = useQueryClient()
  const [accountId, setAccountId] = useState(accounts[0]?.value ?? '')
  const [file, setFile] = useState<File | null>(null)
  const [mapping, setMapping] = useState<Record<string, string>>({})
  const [closingBalance, setClosingBalance] = useState('')
  const [preview, setPreview] = useState<BankStatementPreview | null>(null)
  const [error, setError] = useState<string | null>(null)
  // Renglones que parecen ya cargados pero la persona confirma que son nuevos.
  const [included, setIncluded] = useState<Set<number>>(new Set())

  function form(chosen: File, map: Record<string, string>, account: string = accountId) {
    const data = new FormData()
    data.append('file', chosen)
    if (Object.keys(map).length) data.append('mapping', JSON.stringify(map))
    // Con la cuenta, la vista previa marca lo que ya entró con otro estado de cuenta.
    if (account) data.append('financial_account_id', account)
    return data
  }

  const previewMutation = useMutation({
    mutationFn: async ({ chosen, map, account }: { chosen: File; map: Record<string, string>; account?: string }) =>
      (
        await api.post<BankStatementPreview>('/bank-statements/preview', form(chosen, map, account), {
          timeout: 120000,
        })
      ).data,
    onSuccess: (data) => {
      setPreview(data)
      setMapping(data.mapping)
      setIncluded(new Set())
      setError(null)
    },
    onError: (err) => {
      setPreview(null)
      setError(errorMessage(err))
    },
  })

  const createMutation = useMutation({
    mutationFn: async () => {
      const data = form(file!, mapping)
      if (included.size) data.append('include_rows', JSON.stringify([...included]))
      if (closingBalance.trim()) data.append('closing_balance', closingBalance.trim())
      return (await api.post<BankStatementDetail>('/bank-statements', data, { timeout: 120000 })).data
    },
    onSuccess: (detail) => {
      void queryClient.invalidateQueries({ queryKey: ['bank-statements'] })
      onCreated(detail.statement.id, detail.duplicates_skipped)
    },
    onError: (err) => setError(errorMessage(err)),
  })

  function changeMapping(field: string, column: string) {
    if (!file) return
    const next = { ...mapping }
    if (column) next[field] = column
    else delete next[field]
    setMapping(next)
    // Mandar el campo vacío le dice al servidor que no use la columna detectada.
    previewMutation.mutate({ chosen: file, map: { ...next, ...(column ? {} : { [field]: '' }) } })
  }

  const columnOptions = (preview?.columns ?? []).map((c) => ({ value: c, label: c }))
  const duplicatesCount = preview?.duplicates_count ?? 0
  const importable = (preview?.new_count ?? preview?.total_rows ?? 0) + included.size
  const ready = Boolean(file && preview && !preview.problem && importable > 0 && accountId)

  function toggleIncluded(rowNumber: number) {
    const next = new Set(included)
    if (next.has(rowNumber)) next.delete(rowNumber)
    else next.add(rowNumber)
    setIncluded(next)
  }

  return (
    <Modal title="Subir estado de cuenta" open onClose={onClose} size="lg">
      <h2 className="font-display text-lg font-semibold tracking-tight">Subir estado de cuenta</h2>
      <p className="mt-1 text-sm text-muted">
        Excel (.xlsx) o CSV, como lo descargas de tu banca en línea. Primero verás cómo se lee; nada se guarda hasta que
        confirmes.
      </p>

      <div className="mt-5 grid gap-4 sm:grid-cols-2">
        <SelectInput
          label="Cuenta"
          options={accounts}
          value={accountId}
          onChange={(e) => {
            const next = e.target.value
            setAccountId(next)
            // Lo ya cargado depende de la cuenta: se vuelve a revisar.
            if (file) previewMutation.mutate({ chosen: file, map: mapping, account: next })
          }}
        />
        <TextInput
          label="Saldo final del estado de cuenta (opcional)"
          inputMode="decimal"
          placeholder="0.00"
          value={closingBalance}
          onChange={(e) => setClosingBalance(e.target.value)}
          hint="Lo puedes capturar después. Sin él no se comparan saldos."
        />
      </div>

      <div className="mt-4">
        <input
          type="file"
          accept=".csv,.xlsx,.xlsm,text/csv"
          aria-label="Archivo del estado de cuenta"
          className="block w-full text-sm text-ink-soft file:mr-3 file:rounded file:border file:border-border file:bg-surface file:px-3.5 file:py-2 file:text-sm file:font-medium file:text-ink hover:file:bg-surface-2"
          onChange={(event) => {
            const chosen = event.target.files?.[0] ?? null
            setFile(chosen)
            setPreview(null)
            setMapping({})
            if (chosen) previewMutation.mutate({ chosen, map: {} })
          }}
        />
      </div>

      {error ? <p className="mt-3 rounded bg-neg/10 px-3 py-2 text-sm text-neg">{error}</p> : null}
      {previewMutation.isPending ? <div className="mt-4 h-24 animate-pulse rounded bg-surface-2" /> : null}

      {preview ? (
        <div className="mt-5">
          <h3 className="text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">Columnas</h3>
          <div className="mt-2 grid gap-3 sm:grid-cols-3">
            {Object.keys(FIELD_LABELS).map((field) => (
              <SelectInput
                key={field}
                label={FIELD_LABELS[field]}
                options={columnOptions}
                placeholder="No usar"
                value={mapping[field] ?? ''}
                onChange={(e) => changeMapping(field, e.target.value)}
              />
            ))}
          </div>

          {preview.problem ? (
            <p className="mt-3 rounded bg-warn/10 px-3 py-2 text-sm text-warn">{preview.problem}</p>
          ) : (
            <>
              <p className="mt-4 text-sm text-ink-soft">
                {preview.total_rows} renglones
                {preview.period_start && preview.period_end
                  ? `, del ${formatDate(preview.period_start)} al ${formatDate(preview.period_end)}`
                  : ''}
                . Abonos {formatMoney(preview.deposits)}, cargos {formatMoney(preview.withdrawals)}.
                {preview.skipped_count
                  ? ` Se omiten ${preview.skipped_count} renglones sin fecha o sin importe (encabezados, totales).`
                  : ''}
              </p>
              {(preview.overlaps ?? []).map((overlap) => (
                <p key={overlap.statement_id} className="mt-3 rounded bg-warn/10 px-3 py-2 text-sm text-warn">
                  Este archivo se traslapa del {formatDate(overlap.overlap_start)} al {formatDate(overlap.overlap_end)}{' '}
                  con el estado de cuenta cargado el {formatDate(overlap.created_at)} ({overlap.filename}).{' '}
                  {overlap.duplicates
                    ? `${overlap.duplicates} ${overlap.duplicates === 1 ? 'renglón ya está cargado' : 'renglones ya están cargados'} ahí.`
                    : 'Ningún renglón coincide con lo ya cargado.'}
                </p>
              ))}
              {duplicatesCount ? (
                <p className="mt-3 text-sm text-ink-soft">
                  Se importarán <span className="figures font-medium text-ink">{importable}</span> movimientos nuevos.{' '}
                  {duplicatesCount - included.size > 0
                    ? `${duplicatesCount - included.size} ya estaban cargados y se omitirán.`
                    : ''}
                  {importable === 0 ? ' No hay nada nuevo que importar en este archivo.' : ''}
                </p>
              ) : null}
              <div className="mt-3 max-h-56 overflow-auto rounded border border-border">
                <table className="w-full text-xs">
                  <tbody className="divide-y divide-border">
                    {preview.rows.map((row) => (
                      <tr key={row.row_number}>
                        <td className="whitespace-nowrap px-3 py-1.5 text-muted">{formatDate(row.date)}</td>
                        <td className="px-3 py-1.5">{row.description}</td>
                        <td className="px-3 py-1.5 text-muted">{row.reference ?? ''}</td>
                        <td className="px-3 py-1.5 text-right">
                          <Signed value={row.amount} />
                        </td>
                        {preview.overlaps?.length ? (
                          <td className="px-3 py-1.5 text-right">
                            <DuplicateTag row={row} />
                          </td>
                        ) : null}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {preview.duplicates?.length ? (
                <details className="mt-3 rounded border border-border">
                  <summary className="cursor-pointer px-3 py-2 text-sm font-medium">
                    Ver los {duplicatesCount} renglones ya cargados
                  </summary>
                  <p className="px-3 pb-2 text-xs text-muted">
                    Marca un renglón sólo si es un movimiento distinto que el banco repitió con los mismos datos.
                  </p>
                  <div className="max-h-56 overflow-auto border-t border-border">
                    <table className="w-full text-xs">
                      <tbody className="divide-y divide-border">
                        {preview.duplicates.map((row) => (
                          <tr key={row.row_number}>
                            <td className="px-3 py-1.5">
                              <RowCheckbox
                                checked={included.has(row.row_number)}
                                onChange={() => toggleIncluded(row.row_number)}
                                label={`Incluir de todos modos el renglón ${row.row_number}`}
                              />
                            </td>
                            <td className="whitespace-nowrap px-3 py-1.5 text-muted">{formatDate(row.date)}</td>
                            <td className="px-3 py-1.5">{row.description}</td>
                            <td className="px-3 py-1.5 text-right">
                              <Signed value={row.amount} />
                            </td>
                            <td className="max-w-[160px] truncate px-3 py-1.5 text-muted">
                              {row.duplicate_of?.filename}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </details>
              ) : null}
            </>
          )}
        </div>
      ) : null}

      <div className="mt-6 flex justify-end gap-2">
        <Button variant="ghost" onClick={onClose}>
          Cancelar
        </Button>
        <Button disabled={!ready || createMutation.isPending} onClick={() => createMutation.mutate()}>
          {createMutation.isPending ? 'Importando…' : 'Importar y conciliar'}
        </Button>
      </div>
    </Modal>
  )
}

function StatementView({
  id,
  canWrite,
  initialNotice,
  onBack,
}: {
  id: string
  canWrite: boolean
  initialNotice?: string | null
  onBack: () => void
}) {
  const queryClient = useQueryClient()
  const { canAdmin } = usePermissions()
  const [filter, setFilter] = useState<'ALL' | 'PENDING' | 'DIFF'>('ALL')
  const [picking, setPicking] = useState<BankLine | null>(null)
  const [ignoring, setIgnoring] = useState<BankLine | null>(null)
  const [transferring, setTransferring] = useState<BankLine | null>(null)
  const [settling, setSettling] = useState<BankLine | null>(null)
  const [undoing, setUndoing] = useState<BankLine | null>(null)
  const [balance, setBalance] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(initialNotice ?? null)
  const { data: accounts } = useAccounts()

  const { data, isLoading } = useQuery({
    queryKey: ['bank-statements', 'detail', id],
    queryFn: async () => (await api.get<BankStatementDetail>(`/bank-statements/${id}`)).data,
  })

  function store(detail: BankStatementDetail) {
    queryClient.setQueryData(['bank-statements', 'detail', id], detail)
    void queryClient.invalidateQueries({ queryKey: ['bank-statements', 'list'] })
  }

  const action = useMutation({
    mutationFn: async ({ path, body }: { path: string; body?: unknown }) =>
      (await api.post<BankStatementDetail>(`/bank-statements/${id}${path}`, body ?? {})).data,
    onSuccess: (detail) => {
      store(detail)
      setNotice(null)
    },
    onError: (err) => setNotice(errorMessage(err)),
  })

  const autoMatch = useMutation({
    mutationFn: async () =>
      (await api.post<{ confirmed: number; detail: BankStatementDetail }>(`/bank-statements/${id}/auto-match`)).data,
    onSuccess: (result) => {
      store(result.detail)
      setNotice(
        result.confirmed
          ? `Se conciliaron ${result.confirmed} renglones que sólo tenían un movimiento posible.`
          : 'No hay coincidencias seguras: revisa las propuestas una por una.',
      )
    },
    onError: (err) => setNotice(errorMessage(err)),
  })

  const cancel = useMutation({
    mutationFn: async () => api.post(`/bank-statements/${id}/cancel`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['bank-statements'] })
      onBack()
    },
    onError: (err) => setNotice(errorMessage(err)),
  })

  const saveBalance = useMutation({
    mutationFn: async (value: string) =>
      (await api.patch<BankStatementDetail>(`/bank-statements/${id}`, { closing_balance: value || null })).data,
    onSuccess: (detail) => {
      store(detail)
      setBalance(null)
      setNotice(null)
    },
    onError: (err) => setNotice(errorMessage(err)),
  })

  if (isLoading || !data) return <div className="h-64 animate-pulse rounded-xl bg-surface-2" />

  const { statement, summary, lines } = data
  const open = statement.status === 'OPEN'
  const editable = open && canWrite
  const statementAccount = (accounts ?? []).find((a) => a.id === statement.financial_account_id)
  const others = (accounts ?? []).filter((a) => a.active && a.id !== statement.financial_account_id)
  const processors = others.filter((a) => a.type === 'PROCESSOR')
  const canSettle = canAdmin && statementAccount?.type === 'BANK' && processors.length > 0
  const shown = lines.filter((line) =>
    filter === 'PENDING'
      ? line.status === 'PENDING'
      : filter === 'DIFF'
        ? line.status === 'MATCHED' && Number(line.difference ?? 0) !== 0
        : true,
  )
  const busy = action.isPending || autoMatch.isPending

  return (
    <div>
      <button type="button" className="mb-3 text-sm text-muted hover:text-ink" onClick={onBack}>
        ← Conciliaciones
      </button>
      <PageHeader
        title={statement.account_name ?? 'Conciliación'}
        description={`${formatDate(statement.period_start)} – ${formatDate(statement.period_end)} · ${statement.filename}`}
        actions={
          <>
            <Pill config={STATUS[statement.status] ?? STATUS.OPEN} />
            {editable && summary.pending_count > 0 ? (
              <Button variant="secondary" disabled={busy} onClick={() => autoMatch.mutate()}>
                Conciliar lo seguro
              </Button>
            ) : null}
            {editable ? (
              <Button
                disabled={busy || summary.pending_count > 0 || summary.closing_balance === null}
                title={
                  summary.pending_count > 0
                    ? 'Quedan renglones pendientes'
                    : summary.closing_balance === null
                      ? 'Falta el saldo final del estado de cuenta'
                      : undefined
                }
                onClick={() => action.mutate({ path: '/close' })}
              >
                Cerrar conciliación
              </Button>
            ) : null}
            {statement.status === 'CLOSED' && canAdmin ? (
              <Button variant="secondary" disabled={busy} onClick={() => action.mutate({ path: '/reopen' })}>
                Reabrir
              </Button>
            ) : null}
          </>
        }
      />

      {notice ? <p className="mb-4 rounded bg-accent-soft px-3 py-2 text-sm text-ink">{notice}</p> : null}

      <div className="mb-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">Saldo en banco</div>
          <div className="mt-2">
            {summary.closing_balance !== null ? (
              <Money value={summary.closing_balance} size="lg" />
            ) : (
              <span className="text-sm text-muted">Sin capturar</span>
            )}
          </div>
          {editable ? (
            <button type="button" className="mt-1 text-xs text-accent" onClick={() => setBalance(summary.closing_balance ?? '')}>
              {summary.closing_balance !== null ? 'Corregir' : 'Capturar saldo final'}
            </button>
          ) : null}
        </Card>
        <Card>
          <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">Saldo en libros</div>
          <div className="mt-2">
            <Money value={summary.book_balance} size="lg" />
          </div>
          <div className="mt-1 text-xs text-muted">Al {formatDate(statement.period_end)}</div>
        </Card>
        <Card>
          <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">En tránsito</div>
          <div className="mt-2 space-y-0.5 text-sm">
            <div className="flex justify-between gap-3">
              <span className="text-muted">Entradas sin llegar</span>
              <Signed value={summary.in_transit_in} />
            </div>
            <div className="flex justify-between gap-3">
              <span className="text-muted">Salidas sin cobrar</span>
              <Signed value={summary.in_transit_out} />
            </div>
          </div>
        </Card>
        <Card>
          <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">Sin explicar</div>
          <div className="mt-2">
            {summary.unexplained !== null ? (
              <Money value={summary.unexplained} size="lg" tone={Number(summary.unexplained) === 0 ? 'pos' : 'neg'} />
            ) : (
              <span className="text-sm text-muted">Falta el saldo en banco</span>
            )}
          </div>
          <div className="mt-1 text-xs text-muted">
            {summary.unexplained !== null && Number(summary.unexplained) === 0
              ? 'Banco y libros cuadran'
              : 'Banco menos libros y partidas identificadas'}
          </div>
        </Card>
      </div>

      {summary.alerts.length > 0 ? (
        <div className="mb-4 space-y-1.5">
          {summary.alerts.map((alert) => (
            <div
              key={alert.kind}
              className={`flex flex-wrap items-baseline justify-between gap-2 rounded border px-3 py-2 text-sm ${
                alert.kind === 'BOOK_UNMATCHED' || alert.kind === 'PENDING'
                  ? 'border-warn/30 bg-warn/5 text-ink'
                  : 'border-neg/30 bg-neg/5 text-ink'
              }`}
            >
              <span>
                <span className="figures font-medium">{alert.count}</span> · {alert.message}
              </span>
              {alert.amount !== null ? <Signed value={alert.amount} /> : null}
            </div>
          ))}
        </div>
      ) : (
        <p className="mb-4 rounded border border-pos/30 bg-pos/5 px-3 py-2 text-sm">Sin diferencias por revisar.</p>
      )}

      <div className="mb-2 flex flex-wrap gap-1.5 text-sm">
        {(
          [
            ['ALL', `Todos (${summary.lines_count})`],
            ['PENDING', `Pendientes (${summary.pending_count})`],
            ['DIFF', `Con diferencia (${summary.differences_count})`],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={`rounded-full px-3 py-1 ${filter === key ? 'bg-ink text-bg' : 'bg-surface-2 text-ink-soft hover:text-ink'}`}
            onClick={() => setFilter(key)}
          >
            {label}
          </button>
        ))}
      </div>

      <Table headers={['Fecha', 'Renglón del banco', 'Importe', 'Estado', 'Movimiento registrado', '']} secondary={[4]}>
        {shown.length === 0 ? (
          <tr>
            <td colSpan={6} className="px-4 py-8 text-center text-sm text-muted">
              No hay renglones en este filtro.
            </td>
          </tr>
        ) : (
          shown.map((line) => {
            const suggestion = line.suggestions[0]
            const difference = Number(line.difference ?? 0)
            return (
              <tr key={line.id} className="align-top">
                <td className="whitespace-nowrap px-4 py-3 text-ink-soft">{formatDate(line.date)}</td>
                <td className="px-4 py-3">
                  <div>{line.description}</div>
                  {line.reference ? <div className="font-mono text-xs text-muted">{line.reference}</div> : null}
                </td>
                <td className="whitespace-nowrap px-4 py-3 text-right">
                  <Signed value={line.amount} />
                </td>
                <td className="px-4 py-3">
                  <Pill config={LINE_STATUS[line.status] ?? LINE_STATUS.PENDING} />
                </td>
                <td className="px-4 py-3 text-sm">
                  {line.status === 'MATCHED' ? (
                    <>
                      {line.resolution === 'TRANSFER' || line.resolution === 'SETTLEMENT' ? (
                        <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">
                          {line.resolution === 'TRANSFER' ? 'Traspaso creado aquí' : 'Liquidación creada aquí'}
                        </div>
                      ) : null}
                      {line.matches.map((t) => (
                        <TransactionLine key={t.id} transaction={t} />
                      ))}
                      {difference !== 0 ? (
                        <div className="mt-1 text-xs font-medium text-neg">Diferencia {formatMoney(line.difference)}</div>
                      ) : null}
                    </>
                  ) : line.status === 'IGNORED' ? (
                    <span className="text-muted">{line.note}</span>
                  ) : suggestion ? (
                    <>
                      <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">
                        {suggestion.kind === 'GROUP' ? 'Propuesta: varios movimientos del día' : 'Propuesta'}
                      </div>
                      {suggestion.transactions.map((t) => (
                        <TransactionLine key={t.id} transaction={t} />
                      ))}
                    </>
                  ) : (
                    <span className="text-muted">Sin movimiento que coincida</span>
                  )}
                </td>
                <td className="whitespace-nowrap px-4 py-3 text-right">
                  {!editable ? null : line.status === 'PENDING' ? (
                    <div className="flex flex-wrap justify-end gap-1.5">
                      {suggestion ? (
                        <Button
                          className="!px-2.5 !py-1 text-xs"
                          disabled={busy}
                          onClick={() =>
                            action.mutate({
                              path: `/lines/${line.id}/match`,
                              body: { transaction_ids: suggestion.transactions.map((t) => t.id) },
                            })
                          }
                        >
                          Confirmar
                        </Button>
                      ) : null}
                      <Button variant="secondary" className="!px-2.5 !py-1 text-xs" onClick={() => setPicking(line)}>
                        Buscar
                      </Button>
                      {others.length > 0 ? (
                        <Button
                          variant="secondary"
                          className="!px-2.5 !py-1 text-xs"
                          disabled={busy}
                          onClick={() => setTransferring(line)}
                        >
                          Crear traspaso
                        </Button>
                      ) : null}
                      {canSettle && Number(line.amount) > 0 ? (
                        <Button
                          variant="secondary"
                          className="!px-2.5 !py-1 text-xs"
                          disabled={busy}
                          onClick={() => setSettling(line)}
                        >
                          Liquidación
                        </Button>
                      ) : null}
                      <Button variant="ghost" className="!px-2.5 !py-1 text-xs" onClick={() => setIgnoring(line)}>
                        No corresponde
                      </Button>
                    </div>
                  ) : (
                    <Button
                      variant="ghost"
                      className="!px-2.5 !py-1 text-xs"
                      disabled={busy || (line.resolution === 'SETTLEMENT' && !canAdmin)}
                      title={
                        line.resolution === 'SETTLEMENT' && !canAdmin
                          ? 'Sólo el dueño o un administrador deshace una liquidación'
                          : undefined
                      }
                      onClick={() =>
                        line.resolution === 'TRANSFER' || line.resolution === 'SETTLEMENT'
                          ? setUndoing(line)
                          : action.mutate({ path: `/lines/${line.id}/reset` })
                      }
                    >
                      Deshacer
                    </Button>
                  )}
                </td>
              </tr>
            )
          })
        )}
      </Table>

      {open && data.in_transit.length > 0 ? (
        <div className="mt-8">
          <h2 className="mb-2 text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">
            Registrado en el periodo y sin aparecer en el banco
          </h2>
          <Table headers={['Fecha', 'Movimiento', 'Importe']}>
            {data.in_transit.map((t) => (
              <tr key={t.id}>
                <td className="whitespace-nowrap px-4 py-2.5 text-ink-soft">{formatDate(t.date)}</td>
                <td className="px-4 py-2.5">
                  {t.description}
                  {t.reference ? <span className="ml-2 font-mono text-xs text-muted">{t.reference}</span> : null}
                </td>
                <td className="px-4 py-2.5 text-right">
                  <Signed value={t.amount} />
                </td>
              </tr>
            ))}
          </Table>
        </div>
      ) : null}

      {editable ? (
        <div className="mt-8 text-right">
          <Button
            variant="danger"
            disabled={cancel.isPending}
            onClick={async () => {
              const ok = await confirmDialog({
                title: 'Descartar estado de cuenta',
                message: 'Se descarta este estado de cuenta y sus coincidencias. Los movimientos no cambian.',
                confirmLabel: 'Descartar',
                danger: true,
              })
              if (ok) cancel.mutate()
            }}
          >
            Descartar estado de cuenta
          </Button>
        </div>
      ) : null}

      {picking ? (
        <PickModal
          statementId={id}
          line={picking}
          onClose={() => setPicking(null)}
          onConfirm={(ids) => {
            action.mutate({ path: `/lines/${picking.id}/match`, body: { transaction_ids: ids } })
            setPicking(null)
          }}
        />
      ) : null}

      {ignoring ? (
        <IgnoreModal
          line={ignoring}
          onClose={() => setIgnoring(null)}
          onConfirm={(note) => {
            action.mutate({ path: `/lines/${ignoring.id}/ignore`, body: { note } })
            setIgnoring(null)
          }}
        />
      ) : null}

      {transferring && statementAccount ? (
        <TransferModal
          line={transferring}
          account={statementAccount}
          others={others}
          busy={action.isPending}
          onClose={() => setTransferring(null)}
          onConfirm={(body) => {
            action.mutate({ path: `/lines/${transferring.id}/transfer`, body })
            setTransferring(null)
          }}
        />
      ) : null}

      {settling ? (
        <SettlementModal
          statementId={id}
          line={settling}
          processors={processors}
          busy={action.isPending}
          onClose={() => setSettling(null)}
          onConfirm={(body) => {
            action.mutate({ path: `/lines/${settling.id}/settlement`, body })
            setSettling(null)
          }}
        />
      ) : null}

      {undoing ? (
        <UndoModal
          line={undoing}
          onClose={() => setUndoing(null)}
          onConfirm={(reversalDate) => {
            action.mutate({ path: `/lines/${undoing.id}/reset`, body: { reversal_date: reversalDate } })
            setUndoing(null)
          }}
        />
      ) : null}

      {balance !== null ? (
        <Modal title="Saldo final" open onClose={() => setBalance(null)}>
          <h2 className="font-display text-lg font-semibold tracking-tight">Saldo final del estado de cuenta</h2>
          <p className="mt-1 text-sm text-muted">El saldo con el que cierra el periodo según el banco.</p>
          <div className="mt-4">
            <TextInput
              label="Saldo final"
              inputMode="decimal"
              autoFocus
              value={balance}
              onChange={(e) => setBalance(e.target.value)}
            />
          </div>
          <div className="mt-6 flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setBalance(null)}>
              Cancelar
            </Button>
            <Button disabled={saveBalance.isPending} onClick={() => saveBalance.mutate(balance.trim())}>
              Guardar
            </Button>
          </div>
        </Modal>
      ) : null}
    </div>
  )
}

function TransactionLine({ transaction }: { transaction: BankTransactionBrief }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <span className="min-w-0 truncate">
        <span className="text-muted">{formatDate(transaction.date)}</span> {transaction.description}
      </span>
      <Signed value={transaction.amount} />
    </div>
  )
}

function PickModal({
  statementId,
  line,
  onClose,
  onConfirm,
}: {
  statementId: string
  line: BankLine
  onClose: () => void
  onConfirm: (ids: string[]) => void
}) {
  const [search, setSearch] = useState('')
  const [onlyTransfers, setOnlyTransfers] = useState(false)
  const [chosen, setChosen] = useState<Record<string, number>>({})
  const { data, isLoading } = useQuery({
    queryKey: ['bank-statements', 'candidates', statementId, line.id, search, onlyTransfers],
    queryFn: async () =>
      (
        await api.get<BankTransactionBrief[]>(`/bank-statements/${statementId}/lines/${line.id}/candidates`, {
          params: { search: search || undefined, kind: onlyTransfers ? 'transfers' : undefined },
        })
      ).data,
  })
  const total = Object.values(chosen).reduce((sum, amount) => sum + amount, 0)
  const difference = Math.round((Number(line.amount) - total) * 100) / 100
  const ids = Object.keys(chosen)

  return (
    <Modal title="Buscar movimiento" open onClose={onClose} size="lg">
      <h2 className="font-display text-lg font-semibold tracking-tight">¿A qué movimientos corresponde?</h2>
      <p className="mt-1 text-sm text-muted">
        {formatDate(line.date)} · {line.description} · <span className="figures">{formatMoney(line.amount)}</span>. Puedes
        elegir varios: un depósito puede liquidar varias ventas.
      </p>
      <div className="mt-4">
        <TextInput
          label="Buscar por concepto, referencia o importe"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <label className="mt-2 flex items-center gap-2 text-sm text-ink-soft">
          <input type="checkbox" checked={onlyTransfers} onChange={(e) => setOnlyTransfers(e.target.checked)} />
          Sólo traspasos
        </label>
      </div>
      <div className="mt-3 max-h-72 overflow-auto rounded border border-border">
        {isLoading ? (
          <div className="h-24 animate-pulse bg-surface-2" />
        ) : (data ?? []).length === 0 ? (
          <p className="px-4 py-8 text-center text-sm text-muted">
            No hay movimientos libres cerca de esa fecha. Regístralo primero y vuelve a buscar.
          </p>
        ) : (
          <table className="w-full text-sm">
            <tbody className="divide-y divide-border">
              {data!.map((t) => (
                <tr key={t.id} className="cursor-pointer hover:bg-surface-2">
                  <td className="px-3 py-2">
                    <input
                      type="checkbox"
                      aria-label={`Elegir ${t.description}`}
                      checked={t.id in chosen}
                      onChange={(e) => {
                        const next = { ...chosen }
                        if (e.target.checked) next[t.id] = Number(t.amount)
                        else delete next[t.id]
                        setChosen(next)
                      }}
                    />
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 text-muted">{formatDate(t.date)}</td>
                  <td className="px-3 py-2">
                    {t.description}
                    {t.reference ? <span className="ml-2 font-mono text-xs text-muted">{t.reference}</span> : null}
                  </td>
                  <td className="px-3 py-2 text-right">
                    <Signed value={t.amount} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
        <span className={`text-sm ${ids.length && difference !== 0 ? 'text-neg' : 'text-muted'}`}>
          {ids.length === 0
            ? 'Elige al menos un movimiento.'
            : difference === 0
              ? 'El importe coincide.'
              : `Quedaría una diferencia de ${formatMoney(difference)}, visible como alerta.`}
        </span>
        <div className="flex gap-2">
          <Button variant="ghost" onClick={onClose}>
            Cancelar
          </Button>
          <Button disabled={ids.length === 0} onClick={() => onConfirm(ids)}>
            {difference === 0 || ids.length === 0 ? 'Conciliar' : 'Conciliar con diferencia'}
          </Button>
        </div>
      </div>
    </Modal>
  )
}

function PreviewRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1.5">
      <span className="text-muted">{label}</span>
      <span className="text-right">{children}</span>
    </div>
  )
}

function TransferModal({
  line,
  account,
  others,
  busy,
  onClose,
  onConfirm,
}: {
  line: BankLine
  account: FinancialAccount
  others: FinancialAccount[]
  busy: boolean
  onClose: () => void
  onConfirm: (body: { counterpart_account_id: string; description?: string }) => void
}) {
  const [counterpart, setCounterpart] = useState('')
  const [description, setDescription] = useState('')
  const deposit = Number(line.amount) > 0
  const other = others.find((a) => a.id === counterpart)
  const origin = deposit ? other?.name : account.name
  const destination = deposit ? account.name : other?.name

  return (
    <Modal title="Crear traspaso" open onClose={onClose}>
      <h2 className="font-display text-lg font-semibold tracking-tight">Crear traspaso desde el banco</h2>
      <p className="mt-1 text-sm text-muted">
        {formatDate(line.date)} · {line.description} · <span className="figures">{formatMoney(line.amount)}</span>. Úsalo
        cuando el renglón es dinero entre tus propias cuentas y todavía no está registrado.
      </p>
      <div className="mt-4 space-y-3">
        <SelectInput
          label={deposit ? '¿De qué cuenta vino?' : '¿A qué cuenta fue?'}
          required
          placeholder="Elige la otra cuenta"
          options={others.map((a) => ({ value: a.id, label: a.name }))}
          value={counterpart}
          onChange={(e) => setCounterpart(e.target.value)}
        />
        <TextInput
          label="Concepto (opcional)"
          value={description}
          maxLength={500}
          onChange={(e) => setDescription(e.target.value)}
          placeholder={other ? `Traspaso de ${origin} a ${destination}` : undefined}
        />
      </div>
      {other ? (
        <div className="mt-4 rounded border border-border px-3 py-2 text-sm">
          <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">Vista previa</div>
          <PreviewRow label="Sale de">{origin}</PreviewRow>
          <PreviewRow label="Entra a">{destination}</PreviewRow>
          <PreviewRow label="Fecha">{formatDate(line.date)}</PreviewRow>
          <PreviewRow label="Importe">
            <span className="figures">{formatMoney(Math.abs(Number(line.amount)))}</span>
          </PreviewRow>
          <p className="mt-1 text-xs text-muted">
            Se registra el traspaso con su póliza y queda conciliado con este renglón. Deshacerlo lo revierte con una
            póliza espejo.
          </p>
        </div>
      ) : null}
      <div className="mt-6 flex justify-end gap-2">
        <Button variant="ghost" onClick={onClose}>
          Cancelar
        </Button>
        <Button
          disabled={!counterpart || busy}
          onClick={() => onConfirm({ counterpart_account_id: counterpart, description: description.trim() || undefined })}
        >
          Crear y conciliar
        </Button>
      </div>
    </Modal>
  )
}

function SettlementModal({
  statementId,
  line,
  processors,
  busy,
  onClose,
  onConfirm,
}: {
  statementId: string
  line: BankLine
  processors: FinancialAccount[]
  busy: boolean
  onClose: () => void
  onConfirm: (body: {
    processor_account_id: string
    fee_amount: string
    reference?: string
    fee_tax_rate?: string
    existing_transaction_id?: string
    reason?: string
    confirm_duplicate_income?: boolean
  }) => void
}) {
  const [processorId, setProcessorId] = useState(processors.length === 1 ? processors[0].id : '')
  const [fee, setFee] = useState<string | null>(null)
  const [feeTax, setFeeTax] = useState<string | null>(null)
  // NP4: el depósito ya está en el banco: se liga a ese movimiento.
  const [existingId, setExistingId] = useState('')
  const [reason, setReason] = useState('')
  const [confirmDuplicate, setConfirmDuplicate] = useState(false)
  const { data: preview, isLoading, error } = useQuery({
    queryKey: ['bank-statements', 'settlement-preview', statementId, line.id, processorId],
    enabled: Boolean(processorId),
    queryFn: async () =>
      (
        await api.get<BankSettlementPreview>(
          `/bank-statements/${statementId}/lines/${line.id}/settlement-preview`,
          { params: { processor_account_id: processorId } },
        )
      ).data,
  })
  const feeValue = fee ?? preview?.suggested_fee ?? '0'
  const feeTaxValue = feeTax ?? feeTaxOption(preview?.fee_tax_rate)
  const feeNumber = Number(feeValue)
  const validFee = feeValue.trim() !== '' && Number.isFinite(feeNumber) && feeNumber >= 0
  const net = Number(line.amount)
  const gross = Math.round((net + (validFee ? feeNumber : 0)) * 100) / 100
  const available = Number(preview?.available ?? 0)
  const existing = preview?.existing_candidates.find((item) => item.transaction_id === existingId) ?? null
  const duplicate = existing?.kind === 'INCOME'
  // Con un traspaso existente sólo sale la comisión del procesador.
  const enough = existing?.kind === 'PROCESSOR_TRANSFER' ? (validFee ? feeNumber : 0) <= available : gross <= available
  const confirmed = !duplicate || (confirmDuplicate && reason.trim().length >= 10)

  return (
    <Modal title="Liquidación de procesador" open onClose={onClose}>
      <h2 className="font-display text-lg font-semibold tracking-tight">Este depósito es una liquidación</h2>
      <p className="mt-1 text-sm text-muted">
        {formatDate(line.date)} · {line.description} · <span className="figures">{formatMoney(line.amount)}</span>. El
        banco recibió el neto; el procesador cobró además su comisión. Las ventas ya están en el procesador: no se
        duplican.
      </p>
      <div className="mt-4 space-y-3">
        <SelectInput
          label="Procesador"
          required
          placeholder="Elige el procesador"
          options={processors.map((a) => ({ value: a.id, label: a.name }))}
          value={processorId}
          onChange={(e) => {
            setProcessorId(e.target.value)
            setFee(null)
            setFeeTax(null)
            setExistingId('')
          }}
        />
        {preview ? (
          <TextInput
            label="Comisión"
            inputMode="decimal"
            value={feeValue}
            onChange={(e) => setFee(e.target.value)}
            hint={
              preview.fee_rate
                ? `Sugerida con la comisión del procesador (${(Number(preview.fee_rate) * 100).toFixed(2)} % sobre el bruto). Corrígela con el reporte del procesador.`
                : 'El procesador no tiene comisión configurada: captúrala del reporte.'
            }
          />
        ) : null}
        {preview ? (
          <SelectInput
            label="IVA de la comisión"
            options={FEE_TAX_OPTIONS}
            value={feeTaxValue}
            onChange={(e) => setFeeTax(e.target.value)}
            hint="Según el comprobante fiscal de la comisión."
          />
        ) : null}
      </div>
      {isLoading && processorId ? <div className="mt-4 h-24 animate-pulse rounded bg-surface-2" /> : null}
      {error ? <p className="mt-4 text-sm text-neg">{errorMessage(error)}</p> : null}
      {preview && preview.existing_candidates.length > 0 ? (
        <div className="mt-4 space-y-2 rounded border border-border px-3 py-2 text-sm">
          <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">
            El depósito ya podría estar registrado
          </div>
          <label className="flex cursor-pointer items-center gap-2">
            <input
              type="radio"
              name="settlement-source"
              checked={existingId === ''}
              onChange={() => setExistingId('')}
              className="accent-[hsl(var(--accent))]"
            />
            Crear el depósito (traspaso {preview.processor_name} → {preview.bank_name})
          </label>
          {preview.existing_candidates.map((item) => (
            <label key={item.transaction_id} className="flex cursor-pointer items-center gap-2">
              <input
                type="radio"
                name="settlement-source"
                checked={existingId === item.transaction_id}
                onChange={() => {
                  setExistingId(item.transaction_id)
                  setConfirmDuplicate(false)
                }}
                className="accent-[hsl(var(--accent))]"
              />
              <span>
                Ligar {item.kind === 'INCOME' ? 'la venta' : 'el traspaso'} del {formatDate(item.date)} ·{' '}
                {item.description} · <span className="figures">{formatMoney(item.amount)}</span>
              </span>
            </label>
          ))}
          {existing?.kind === 'PROCESSOR_TRANSFER' ? (
            <p className="text-xs text-muted">No se crea otro depósito: sólo se registra la comisión.</p>
          ) : null}
          {duplicate ? (
            <div className="space-y-2">
              <p className="text-xs text-neg">
                Esa venta se cancela con su reverso (ya estaba al bruto en {preview.processor_name}) y en su lugar se
                registra el traspaso. El banco queda igual.
              </p>
              <TextInput
                label="Motivo"
                required
                minLength={10}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
              <label className="flex cursor-pointer items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={confirmDuplicate}
                  onChange={(e) => setConfirmDuplicate(e.target.checked)}
                  className="h-4 w-4 accent-[hsl(var(--accent))]"
                />
                Confirmo que esta venta es el depósito y se cancela
              </label>
            </div>
          ) : null}
        </div>
      ) : null}
      {preview ? (
        <div className="mt-4 rounded border border-border px-3 py-2 text-sm">
          <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">Vista previa</div>
          <PreviewRow label="Bruto que sale de">
            {preview.processor_name} · <span className="figures">{formatMoney(gross)}</span>
          </PreviewRow>
          <PreviewRow label="Neto que entra a">
            {preview.bank_name} · <span className="figures">{formatMoney(preview.net_amount)}</span>
          </PreviewRow>
          <PreviewRow label="Comisión (gasto)">
            <span className="figures">{formatMoney(validFee ? feeNumber : 0)}</span>
            {validFee && feeBreakdown(feeNumber, feeTaxValue).tax > 0 ? (
              <>
                {' '}
                (base <span className="figures">{formatMoney(feeBreakdown(feeNumber, feeTaxValue).base)}</span> · IVA
                acreditable <span className="figures">{formatMoney(feeBreakdown(feeNumber, feeTaxValue).tax)}</span>)
              </>
            ) : null}
          </PreviewRow>
          <PreviewRow label="Por liquidar en el procesador">
            <span className="figures">{formatMoney(preview.available)}</span>
          </PreviewRow>
          {!enough ? (
            <p className="mt-1 text-xs font-medium text-neg">
              El bruto es mayor que lo pendiente de liquidar en {preview.processor_name}. Revisa que las ventas con
              tarjeta de esos días estén registradas.
            </p>
          ) : null}
        </div>
      ) : null}
      <div className="mt-6 flex justify-end gap-2">
        <Button variant="ghost" onClick={onClose}>
          Cancelar
        </Button>
        <Button
          disabled={!preview || !validFee || !enough || !confirmed || busy}
          onClick={() =>
            onConfirm({
              processor_account_id: processorId,
              fee_amount: feeNumber.toFixed(2),
              reference: line.reference ?? undefined,
              fee_tax_rate: feeTaxValue,
              ...(existing
                ? {
                    existing_transaction_id: existing.transaction_id,
                    reason: duplicate ? reason.trim() : undefined,
                    confirm_duplicate_income: duplicate ? confirmDuplicate : undefined,
                  }
                : {}),
            })
          }
        >
          Registrar y conciliar
        </Button>
      </div>
    </Modal>
  )
}

function UndoModal({
  line,
  onClose,
  onConfirm,
}: {
  line: BankLine
  onClose: () => void
  onConfirm: (reversalDate: 'original' | 'today') => void
}) {
  const [when, setWhen] = useState<'original' | 'today'>('original')
  const what = line.resolution === 'SETTLEMENT' ? 'la liquidación' : 'el traspaso'
  return (
    <Modal title="Deshacer" open onClose={onClose}>
      <h2 className="font-display text-lg font-semibold tracking-tight">Deshacer {what}</h2>
      <p className="mt-1 text-sm text-muted">
        Este renglón creó {what}. Al deshacerlo se revierte con una póliza espejo (nada se borra) y el renglón vuelve a
        pendiente.
      </p>
      <div className="mt-4 space-y-2 text-sm">
        <label className="flex items-start gap-2">
          <input type="radio" checked={when === 'original'} onChange={() => setWhen('original')} className="mt-1" />
          <span>
            En su fecha original ({formatDate(line.date)})
            <span className="block text-xs text-muted">Recomendado. El mes debe estar abierto.</span>
          </span>
        </label>
        <label className="flex items-start gap-2">
          <input type="radio" checked={when === 'today'} onChange={() => setWhen('today')} className="mt-1" />
          <span>
            Con fecha de hoy
            <span className="block text-xs text-muted">Si el mes de la operación ya está cerrado.</span>
          </span>
        </label>
      </div>
      <div className="mt-6 flex justify-end gap-2">
        <Button variant="ghost" onClick={onClose}>
          Cancelar
        </Button>
        <Button variant="danger" onClick={() => onConfirm(when)}>
          Deshacer
        </Button>
      </div>
    </Modal>
  )
}

function IgnoreModal({
  line,
  onClose,
  onConfirm,
}: {
  line: BankLine
  onClose: () => void
  onConfirm: (note: string) => void
}) {
  const [note, setNote] = useState('')
  return (
    <Modal title="No corresponde" open onClose={onClose}>
      <h2 className="font-display text-lg font-semibold tracking-tight">Este renglón no corresponde a ningún movimiento</h2>
      <p className="mt-1 text-sm text-muted">
        {formatDate(line.date)} · {line.description} · <span className="figures">{formatMoney(line.amount)}</span>. Si es
        dinero real que falta registrar (una comisión, un depósito), regístralo y lígalo; usa esto sólo cuando no deba
        estar en tus libros.
      </p>
      <div className="mt-4">
        <TextInput
          label="Motivo"
          autoFocus
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="Ej. traspaso entre cuentas propias ya registrado en otro renglón"
        />
      </div>
      <div className="mt-6 flex justify-end gap-2">
        <Button variant="ghost" onClick={onClose}>
          Cancelar
        </Button>
        <Button disabled={!note.trim()} onClick={() => onConfirm(note.trim())}>
          Marcar
        </Button>
      </div>
    </Modal>
  )
}
