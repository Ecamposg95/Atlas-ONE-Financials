/** Detalle de una cuenta por cobrar/pagar: días, historial y sus pólizas.
 *
 *  El patrón FINNOVA: la fila abre un panel lateral y el contexto de la lista
 *  no se pierde. Aquí viven las tres preguntas de una factura: ¿hace cuánto
 *  venció?, ¿qué cobros lleva?, ¿cómo quedó asentada? Y al final, quién la
 *  cambió y cuáles eran los valores anteriores (HU-09).
 */

import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { HistoryTimeline } from '@/components/ui/HistoryTimeline'
import { Money } from '@/components/ui/Money'
import { CfdiFields, cfdiChanges, cfdiFrom } from '@/features/fiscal/CfdiOperationFields'
import { ProvenanceLine } from '@/features/imports/ProvenanceLine'
import { formatDate, formatMoney } from '@/lib/format'
import { useAccounts } from '@/lib/hooks'
import type { Contact, Debt, JournalEntry, LedgerAccount, Page, PayableDebt, Settlement } from '@/types/api'
import { promptDialog } from '@/stores/dialogStore'
import { PayableEditModal } from '@/features/debts/PayableEditModal'
import { ReceivableCorrectModal } from '@/features/debts/ReceivableCorrectModal'

function daysBetween(iso: string): number {
  const due = new Date(`${iso}T00:00:00`)
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  return Math.round((today.getTime() - due.getTime()) / 86_400_000)
}

export function DebtDetailPanel({
  debt,
  kind,
  contactName,
  onClose,
  onPay,
  payLabel,
  customer,
  onSaved,
  canWrite,
  canAccounting,
  vendors,
  customers,
}: {
  debt: Debt
  kind: 'receivables' | 'payables'
  contactName: string
  onClose: () => void
  onPay: () => void
  payLabel: string
  /** Cuentas por cobrar: el cliente filtra los usos de CFDI. */
  customer?: Contact
  onSaved?: () => void
  /** Cobrar/pagar y guardar datos: Captura en adelante (el API rechaza a Consulta). */
  canWrite: boolean
  /** Las pólizas son de Contabilidad: dueño, administrador y contador. */
  canAccounting: boolean
  /** Cuentas por pagar: proveedores para el formulario de Editar (R3-04). */
  vendors?: Contact[]
  /** Cuentas por cobrar: clientes para el formulario de Corregir (G6a). */
  customers?: Contact[]
}) {
  const sourceType = kind === 'receivables' ? 'receivable' : 'payable'
  const settlementPath = kind === 'receivables' ? 'collections' : 'payments'
  const queryClient = useQueryClient()

  const { data: accounts } = useAccounts()
  const movementsQuery = useQuery({
    queryKey: [kind, debt.id, settlementPath],
    queryFn: async () => (await api.get<Settlement[]>(`/${kind}/${debt.id}/${settlementPath}`)).data,
  })
  const entriesQuery = useQuery({
    queryKey: ['journal-entry', sourceType, debt.id],
    queryFn: async () =>
      (
        await api.get<Page<JournalEntry>>('/accounting/journal-entries', {
          params: { source_type: sourceType, source_id: debt.id },
        })
      ).data,
    enabled: canAccounting,
  })
  const { data: ledgerAccounts } = useQuery({
    queryKey: ['accounting', 'accounts'],
    queryFn: async () => (await api.get<LedgerAccount[]>('/accounting/accounts')).data,
    enabled: canAccounting,
  })

  const accountName = useMemo(() => {
    const map = new Map((accounts ?? []).map((account) => [account.id, account.name]))
    return (id: string) => map.get(id) ?? '—'
  }, [accounts])
  const ledgerLabel = useMemo(() => {
    const map = new Map(
      (ledgerAccounts ?? []).map((account) => [account.id, `${account.code} ${account.name}`]),
    )
    return (id: string) => map.get(id) ?? id
  }, [ledgerAccounts])

  const [cfdi, setCfdi] = useState(() => cfdiFrom(debt))
  const [cfdiMessage, setCfdiMessage] = useState<{ tone: 'pos' | 'neg'; text: string } | null>(null)
  useEffect(() => {
    setCfdi(cfdiFrom(debt))
  }, [debt])
  const cfdiPending = Object.keys(cfdiChanges(cfdi, debt)).length > 0
  const saveCfdi = useMutation({
    mutationFn: async () => {
      await api.patch(`/${kind}/${debt.id}`, cfdiChanges(cfdi, debt))
    },
    onSuccess: () => {
      setCfdiMessage({ tone: 'pos', text: 'Datos de factura guardados.' })
      onSaved?.()
    },
    onError: (err) => setCfdiMessage({ tone: 'neg', text: errorMessage(err) }),
  })

  // R2·HU-02.a: revertir UN pago o cobro sin cancelar la cuenta completa.
  const [reverseMessage, setReverseMessage] = useState<string | null>(null)
  const reverseSettlement = useMutation({
    mutationFn: async ({ id, reason }: { id: string; reason: string }) => {
      await api.post(`/${kind}/${debt.id}/${settlementPath}/${id}/reverse`, { reason: reason.trim() })
    },
    onSuccess: () => {
      setReverseMessage(null)
      void queryClient.invalidateQueries({ queryKey: [kind, debt.id, settlementPath] })
      void queryClient.invalidateQueries({ queryKey: ['journal-entry', sourceType, debt.id] })
      void queryClient.invalidateQueries({ queryKey: ['transactions'] })
      onSaved?.()
    },
    onError: (err) => setReverseMessage(errorMessage(err)),
  })

  async function askReverse(settlement: Settlement) {
    const what = kind === 'receivables' ? 'cobro' : 'pago'
    const effect =
      kind === 'receivables'
        ? `Los ${formatMoney(settlement.amount)} salen de ${accountName(settlement.financial_account_id)} y el cliente vuelve a deberlos.`
        : `Los ${formatMoney(settlement.amount)} regresan a ${accountName(settlement.financial_account_id)} y vuelves a deberlos.`
    const reason = await promptDialog({
      title: `Revertir el ${what} del ${formatDate(settlement.date)}`,
      message: `${effect} Se registra un reverso con fecha de hoy; el original no se borra.`,
      inputLabel: `¿Por qué lo reviertes? Queda en el historial junto con quién revirtió el ${what}.`,
      minLength: 3,
      confirmLabel: `Revertir ${what}`,
      danger: true,
    })
    if (reason === null) return
    reverseSettlement.mutate({ id: settlement.id, reason })
  }

  // R3-04: editar una cuenta por pagar viva (monto y fecha con reverso).
  const [editing, setEditing] = useState(false)
  // G6a: corregir una cuenta por cobrar viva (fecha, monto e IVA con reverso).
  const canEdit = canWrite && debt.status !== 'CANCELLED'
  const editLabel = kind === 'receivables' ? 'Corregir' : 'Editar'

  const days = daysBetween(debt.due_date)
  const open = ['OPEN', 'PARTIAL', 'OVERDUE'].includes(debt.display_status)
  const movements = movementsQuery.data ?? []
  const entries = entriesQuery.data?.items ?? []

  return (
    <div className="fixed inset-0 z-40">
      <div className="absolute inset-0 bg-black/45" onClick={onClose} aria-hidden />
      <aside
        role="dialog"
        aria-label={`Detalle de ${debt.description}`}
        className="absolute inset-y-0 right-0 flex w-full max-w-md flex-col border-l border-border bg-surface shadow-2xl"
      >
        <div className="flex items-start justify-between gap-3 border-b border-border px-5 py-4">
          <div className="min-w-0">
            <p className="text-xs text-muted">{contactName}</p>
            <h2 className="mt-0.5 font-medium">{debt.description}</h2>
            <p className={`mt-1 text-sm ${debt.is_overdue ? 'font-medium text-neg' : 'text-muted'}`}>
              {debt.is_overdue
                ? `Vencida hace ${days} día${days === 1 ? '' : 's'}`
                : days >= 0
                  ? `Venció ${formatDate(debt.due_date)}`
                  : `Vence en ${-days} día${days === -1 ? '' : 's'} (${formatDate(debt.due_date)})`}
            </p>
            <ProvenanceLine sourceType={sourceType} sourceId={debt.id} className="mt-1" />
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Cerrar detalle"
            className="rounded-lg p-1.5 text-muted transition-colors hover:bg-surface-2 hover:text-ink"
          >
            ✕
          </button>
        </div>

        <div className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
          <div className="grid grid-cols-3 gap-3 text-center">
            <div className="rounded-lg bg-surface-2/60 px-2 py-2.5">
              <p className="text-[10px] uppercase tracking-wider text-muted">Total</p>
              <p className="figures mt-0.5 text-sm font-semibold">{formatMoney(debt.amount)}</p>
            </div>
            <div className="rounded-lg bg-surface-2/60 px-2 py-2.5">
              <p className="text-[10px] uppercase tracking-wider text-muted">
                {kind === 'receivables' ? 'Cobrado' : 'Pagado'}
              </p>
              <p className="figures mt-0.5 text-sm font-semibold">{formatMoney(debt.amount_paid)}</p>
            </div>
            <div className="rounded-lg bg-surface-2/60 px-2 py-2.5">
              <p className="text-[10px] uppercase tracking-wider text-muted">Saldo</p>
              <p className="mt-0.5">
                <Money value={debt.balance} tone={debt.is_overdue ? 'neg' : 'ink'} />
              </p>
            </div>
          </div>

          <section>
            <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted">
              {kind === 'receivables' ? 'Cobros registrados' : 'Pagos registrados'}
            </h3>
            {movementsQuery.isLoading ? (
              <div className="h-12 animate-pulse rounded-lg bg-surface-2" />
            ) : movements.length === 0 ? (
              <p className="text-sm text-muted">
                {kind === 'receivables' ? 'Todavía no te pagan nada.' : 'Todavía no pagas nada.'}
              </p>
            ) : (
              <ul className="divide-y divide-border text-sm">
                {movements.map((movement) => (
                  <li key={movement.id} className="flex items-center justify-between gap-3 py-2">
                    <span className="text-muted">
                      {formatDate(movement.date)}
                      <span className="ml-2 text-xs">
                        {kind === 'receivables' ? 'entró a' : 'salió de'}{' '}
                        {accountName(movement.financial_account_id)}
                      </span>
                      {movement.reversed ? (
                        <span className="ml-2 text-xs text-neg">
                          Revertido{movement.reversal_date ? ` el ${formatDate(movement.reversal_date)}` : ''}
                        </span>
                      ) : null}
                    </span>
                    <span className="flex items-center gap-2">
                      <span className={`figures font-medium ${movement.reversed ? 'text-muted line-through' : ''}`}>
                        {formatMoney(movement.amount)}
                      </span>
                      {canWrite && !movement.reversed && debt.status !== 'CANCELLED' ? (
                        <Button
                          variant="ghost"
                          className="px-2! py-1! text-xs"
                          disabled={reverseSettlement.isPending}
                          onClick={() => askReverse(movement)}
                        >
                          Revertir
                        </Button>
                      ) : null}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            {reverseMessage ? <p className="mt-2 text-sm text-neg">{reverseMessage}</p> : null}
          </section>

          {canAccounting ? (
          <section>
            <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted">
              Así lo registró Atlas Financials
            </h3>
            {entriesQuery.isLoading ? (
              <div className="h-16 animate-pulse rounded-lg bg-surface-2" />
            ) : entries.length === 0 ? (
              <p className="text-sm text-muted">Aún sin pólizas.</p>
            ) : (
              <div className="space-y-4">
                {entries.map((entry) => (
                  <div key={entry.id} className="rounded-lg border border-border px-3 py-2.5">
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="figures text-xs font-semibold">{entry.folio}</span>
                      <span className="text-xs text-muted">{formatDate(entry.date)}</span>
                    </div>
                    <table className="mt-2 w-full text-xs">
                      <tbody className="divide-y divide-border">
                        {entry.lines.map((line) => (
                          <tr key={line.id}>
                            <td className="py-1 pr-2">{ledgerLabel(line.account_id)}</td>
                            <td className="figures py-1 text-right">
                              {Number(line.debit) > 0 ? formatMoney(line.debit) : '—'}
                            </td>
                            <td className="figures py-1 pl-3 text-right">
                              {Number(line.credit) > 0 ? formatMoney(line.credit) : '—'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ))}
              </div>
            )}
          </section>
          ) : null}

          {kind === 'receivables' && canWrite ? (
            <section>
              <h3 className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-muted">
                Datos para la factura
              </h3>
              <p className="mb-3 text-xs text-muted">
                Opcionales. Se pueden corregir en cualquier momento: no cambian tus números.
              </p>
              <form
                className="space-y-3"
                onSubmit={(event) => {
                  event.preventDefault()
                  setCfdiMessage(null)
                  saveCfdi.mutate()
                }}
              >
                <CfdiFields
                  collapsible={false}
                  value={cfdi}
                  onChange={(next) => {
                    setCfdiMessage(null)
                    setCfdi(next)
                  }}
                  customer={customer}
                />
                {cfdiMessage ? (
                  <p className={`text-sm ${cfdiMessage.tone === 'pos' ? 'text-pos' : 'text-neg'}`}>
                    {cfdiMessage.text}
                  </p>
                ) : null}
                <div className="flex justify-end">
                  <Button type="submit" variant="secondary" disabled={!cfdiPending || saveCfdi.isPending}>
                    {saveCfdi.isPending ? 'Guardando…' : 'Guardar datos de factura'}
                  </Button>
                </div>
              </form>
            </section>
          ) : null}

          <section>
            <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted">
              Historial de cambios
            </h3>
            <HistoryTimeline endpoint={`/${kind}`} entityId={debt.id} />
          </section>
        </div>

        {(open && canWrite) || canEdit ? (
          <div className="flex gap-2 border-t border-border px-5 py-3">
            {canEdit ? (
              <Button variant="secondary" className={open && canWrite ? '' : 'w-full'} onClick={() => setEditing(true)}>
                {editLabel}
              </Button>
            ) : null}
            {open && canWrite ? (
              <Button className="flex-1" onClick={onPay}>
                {payLabel}
              </Button>
            ) : null}
          </div>
        ) : null}
      </aside>
      {canEdit && kind === 'receivables' ? (
        <ReceivableCorrectModal
          debt={debt}
          customers={customers ?? (customer ? [customer] : [])}
          open={editing}
          onClose={() => setEditing(false)}
          onSaved={() => {
            void queryClient.invalidateQueries({ queryKey: ['journal-entry', sourceType, debt.id] })
            void queryClient.invalidateQueries({ queryKey: ['accounting'] })
            onSaved?.()
          }}
        />
      ) : null}
      {canEdit && kind === 'payables' ? (
        <PayableEditModal
          debt={debt as PayableDebt}
          vendors={vendors ?? []}
          open={editing}
          onClose={() => setEditing(false)}
          onSaved={() => {
            void queryClient.invalidateQueries({ queryKey: ['journal-entry', sourceType, debt.id] })
            void queryClient.invalidateQueries({ queryKey: [kind, debt.id, settlementPath] })
            onSaved?.()
          }}
        />
      ) : null}
    </div>
  )
}
