import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { usePermissions } from '@/lib/permissions'
import { formatDate, formatMoney, today } from '@/lib/format'
import type { FinancialAccount, Page, Settlement } from '@/types/api'
import { toast } from '@/stores/toastStore'
import { confirmDialog } from '@/stores/dialogStore'
import { LinkedSettlementForm } from './LinkedSettlementForm'

/** NP3b · IVA de la comisión según el comprobante del procesador. */
export const FEE_TAX_OPTIONS = [
  { value: '0', label: 'Sin desglose' },
  { value: '0.16', label: 'IVA 16 % desglosado' },
  { value: '0.08', label: 'IVA 8 % desglosado' },
]

/** "0.1600" → "0.16": la tasa como la trae el servidor, a la opción del selector. */
export function feeTaxOption(rate: string | null | undefined): string {
  const value = Number(rate ?? 0)
  if (value === 0.16) return '0.16'
  if (value === 0.08) return '0.08'
  return '0'
}

/** Base e IVA de una comisión que es el total del comprobante (el IVA por diferencia). */
export function feeBreakdown(fee: number, rate: string): { base: number; tax: number } {
  const value = Number(rate)
  if (!value || !fee) return { base: fee, tax: 0 }
  const base = Math.round((fee / (1 + value)) * 100) / 100
  return { base, tax: Math.round((fee - base) * 100) / 100 }
}


/** Registrar una liquidación del procesador (NetPay → banco) y ver su historial.
 *  El bruto sale del procesador, el neto llega al banco y la comisión es gasto. */
export function SettlementsModal({
  processor,
  banks,
  onClose,
}: {
  processor: FinancialAccount | null
  banks: FinancialAccount[]
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const { canAdmin: canSettle, canAccounting } = usePermissions()
  const [error, setError] = useState<string | null>(null)
  const [form, setForm] = useState(() => emptyForm(processor))
  // Corregir el IVA de una comisión ya registrada (sin mover dinero).
  const [editing, setEditing] = useState<{ id: string; rate: string; reason: string } | null>(null)
  // NP4: el depósito ya está en el banco: se liga en vez de crear otro.
  const [alreadyInBank, setAlreadyInBank] = useState(false)

  const { data: history } = useQuery({
    queryKey: ['settlements', processor?.id],
    queryFn: async () => (await api.get<Page<Settlement>>(`/accounts/${processor!.id}/settlements?limit=20`)).data,
    enabled: processor !== null,
  })

  function invalidate() {
    void queryClient.invalidateQueries({ queryKey: ['settlements', processor?.id] })
    void queryClient.invalidateQueries({ queryKey: ['accounts'] })
    void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    void queryClient.invalidateQueries({ queryKey: ['transactions'] })
    void queryClient.invalidateQueries({ queryKey: ['expenses'] })
    void queryClient.invalidateQueries({ queryKey: ['income'] })
    void queryClient.invalidateQueries({ queryKey: ['settlement-candidates', processor?.id] })
  }

  const createMutation = useMutation({
    mutationFn: async () => {
      const payload: Record<string, unknown> = {
        date: form.date,
        gross_amount: form.gross_amount,
        fee_amount: form.fee_amount || '0',
        fee_tax_rate: form.fee_tax_rate,
      }
      if (form.bank_account_id) payload.bank_account_id = form.bank_account_id
      if (form.reference) payload.reference = form.reference
      await api.post(`/accounts/${processor!.id}/settlements`, payload)
    },
    onSuccess: () => {
      invalidate()
      setForm(emptyForm(processor))
      setError(null)
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const feeTaxMutation = useMutation({
    mutationFn: async (edit: { id: string; rate: string; reason: string }) => {
      await api.patch(`/accounts/${processor!.id}/settlements/${edit.id}/fee-tax`, {
        fee_tax_rate: edit.rate,
        reason: edit.reason,
      })
    },
    onSuccess: () => {
      invalidate()
      setEditing(null)
      toast('IVA de la comisión corregido. El dinero no se movió.', 'pos')
    },
    onError: (err) => toast(errorMessage(err), 'neg'),
  })

  const cancelMutation = useMutation({
    mutationFn: async (settlementId: string) => {
      await api.delete(`/accounts/${processor!.id}/settlements/${settlementId}`)
    },
    onSuccess: invalidate,
    onError: (err) => toast(errorMessage(err), 'neg'),
  })

  const gross = Number(form.gross_amount) || 0
  const fee = Number(form.fee_amount) || 0
  const net = gross - fee
  const breakdown = feeBreakdown(fee, form.fee_tax_rate)
  const pending = Number(processor?.current_balance ?? 0)

  return (
    <Modal title={`Liquidaciones · ${processor?.name ?? ''}`} open={processor !== null} onClose={onClose} size="lg">
      <div className="space-y-6">
        {canSettle ? (
          <label className="flex cursor-pointer items-center gap-1.5 text-sm">
            <input
              type="checkbox"
              checked={alreadyInBank}
              onChange={(event) => setAlreadyInBank(event.target.checked)}
              className="h-4 w-4 accent-[hsl(var(--accent))]"
            />
            El depósito ya está registrado en el banco
          </label>
        ) : null}
        {canSettle && alreadyInBank && processor ? (
          <LinkedSettlementForm
            processor={processor}
            banks={banks}
            onDone={() => {
              invalidate()
              toast('Liquidación registrada sin duplicar el depósito.', 'pos')
            }}
          />
        ) : canSettle ? (
          <form
            onSubmit={(event) => {
              event.preventDefault()
              createMutation.mutate()
            }}
            className="space-y-4"
          >
            <p className="text-sm text-muted">
              Por liquidar: <span className="figures font-medium text-ink">{formatMoney(pending)}</span>. El bruto
              sale del procesador, el neto llega al banco y la comisión se registra como gasto.
            </p>
            <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
              <TextInput
                label="Bruto liquidado"
                type="number"
                min="0.01"
                step="0.01"
                required
                autoFocus
                value={form.gross_amount}
                onChange={(event) => {
                  const grossValue = event.target.value
                  // La comisión se precarga con la tasa pactada; se puede corregir.
                  const rate = Number(processor?.fee_rate ?? 0)
                  const suggested = rate > 0 && grossValue ? (Number(grossValue) * rate).toFixed(2) : form.fee_amount
                  setForm({ ...form, gross_amount: grossValue, fee_amount: suggested })
                }}
              />
              <TextInput
                label="Comisión"
                type="number"
                min="0"
                step="0.01"
                value={form.fee_amount}
                onChange={(event) => setForm({ ...form, fee_amount: event.target.value })}
              />
              <div className="space-y-1">
                <div className="text-[11px] font-semibold tracking-wide text-muted">Neto al banco</div>
                <div className={`figures py-2.5 text-lg font-semibold ${net > 0 ? 'text-ink' : 'text-neg'}`}>
                  {formatMoney(net)}
                </div>
              </div>
            </div>
            <div className="grid grid-cols-2 gap-4">
              <SelectInput
                label="IVA de la comisión"
                options={FEE_TAX_OPTIONS}
                value={form.fee_tax_rate}
                onChange={(event) => setForm({ ...form, fee_tax_rate: event.target.value })}
                hint="Según el comprobante fiscal de la comisión."
              />
              <div className="space-y-1">
                <div className="text-[11px] font-semibold tracking-wide text-muted">Se registra</div>
                <div className="py-2.5 text-sm text-muted">
                  {breakdown.tax > 0 ? (
                    <>
                      Comisiones bancarias <span className="figures text-ink">{formatMoney(breakdown.base)}</span> · IVA
                      acreditable <span className="figures text-ink">{formatMoney(breakdown.tax)}</span>
                    </>
                  ) : (
                    <>
                      Comisiones bancarias <span className="figures text-ink">{formatMoney(fee)}</span>
                    </>
                  )}
                </div>
              </div>
            </div>
            <div className="grid grid-cols-2 gap-4">
              <TextInput
                label="Fecha del depósito"
                type="date"
                required
                max={today()}
                value={form.date}
                onChange={(event) => setForm({ ...form, date: event.target.value })}
              />
              <TextInput
                label="Referencia (opcional)"
                placeholder="Folio del depósito"
                value={form.reference}
                onChange={(event) => setForm({ ...form, reference: event.target.value })}
              />
            </div>
            <SelectInput
              label="Banco donde liquida"
              required
              placeholder="Elige el banco"
              options={banks.map((bank) => ({ value: bank.id, label: bank.name }))}
              value={form.bank_account_id}
              onChange={(event) => setForm({ ...form, bank_account_id: event.target.value })}
            />
            {error ? <p className="text-sm text-neg">{error}</p> : null}
            <div className="flex justify-end gap-2">
              <Button type="submit" disabled={createMutation.isPending || net <= 0}>
                {createMutation.isPending ? 'Registrando…' : 'Registrar liquidación'}
              </Button>
            </div>
          </form>
        ) : (
          <p className="text-sm text-muted">Sólo quien administra la empresa registra liquidaciones.</p>
        )}

        <div>
          <h3 className="mb-2 text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">Historial</h3>
          {(history?.items ?? []).length === 0 ? (
            <p className="text-sm text-muted">Todavía no hay liquidaciones de este procesador.</p>
          ) : (
            <ul className="divide-y divide-border rounded-lg border border-border">
              {history!.items.map((item) => (
                <li key={item.id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
                  <div className="min-w-0">
                    <div className={item.status === 'CANCELLED' ? 'text-muted line-through' : ''}>
                      {formatDate(item.date)}
                      {item.reference ? ` · ${item.reference}` : ''}
                      {item.link_kind === 'TRANSFER' ? (
                        <span className="ml-2 text-xs text-muted">· ligada a un traspaso existente</span>
                      ) : item.link_kind === 'DUPLICATE_INCOME' ? (
                        <span className="ml-2 text-xs text-muted">· en lugar de una venta duplicada</span>
                      ) : null}
                    </div>
                    <div className="text-xs text-muted">
                      Bruto <span className="figures">{formatMoney(item.gross_amount)}</span> · comisión{' '}
                      <span className="figures">{formatMoney(item.fee_amount)}</span>
                      {Number(item.fee_tax_amount) > 0 ? (
                        <>
                          {' '}
                          (IVA <span className="figures">{formatMoney(item.fee_tax_amount)}</span>)
                        </>
                      ) : Number(item.fee_amount) > 0 ? (
                        ' · sin desglose'
                      ) : null}
                    </div>
                    {editing?.id === item.id ? (
                      <form
                        className="mt-2 flex flex-wrap items-end gap-2"
                        onSubmit={(event) => {
                          event.preventDefault()
                          feeTaxMutation.mutate(editing)
                        }}
                      >
                        <SelectInput
                          label="IVA de la comisión"
                          options={FEE_TAX_OPTIONS}
                          value={editing.rate}
                          onChange={(event) => setEditing({ ...editing, rate: event.target.value })}
                        />
                        <TextInput
                          label="Motivo"
                          required
                          minLength={3}
                          placeholder="Comprobante con IVA"
                          value={editing.reason}
                          onChange={(event) => setEditing({ ...editing, reason: event.target.value })}
                        />
                        <Button type="submit" className="!px-2 !py-1 text-xs" disabled={feeTaxMutation.isPending}>
                          Guardar
                        </Button>
                        <Button type="button" variant="ghost" className="!px-2 !py-1 text-xs" onClick={() => setEditing(null)}>
                          Cerrar
                        </Button>
                      </form>
                    ) : null}
                  </div>
                  <div className="flex items-center gap-2">
                    <span className={`figures font-medium ${item.status === 'CANCELLED' ? 'text-muted' : 'text-ink'}`}>
                      {formatMoney(item.net_amount)}
                    </span>
                    {item.status === 'ACTIVE' && canAccounting && Number(item.fee_amount) > 0 && editing?.id !== item.id ? (
                      <Button
                        variant="ghost"
                        className="!px-2 !py-1 text-xs"
                        onClick={() => setEditing({ id: item.id, rate: feeTaxOption(item.fee_tax_rate), reason: '' })}
                      >
                        IVA
                      </Button>
                    ) : null}
                    {item.status === 'ACTIVE' && canSettle ? (
                      <Button
                        variant="ghost"
                        className="!px-2 !py-1 text-xs"
                        disabled={cancelMutation.isPending}
                        onClick={async () => {
                          const ok = await confirmDialog({
                            title: 'Cancelar liquidación',
                            message:
                              item.link_kind === 'TRANSFER'
                                ? '¿Cancelar esta liquidación? Se revierte la comisión; el traspaso que ya estaba en el banco se queda.'
                                : item.link_kind === 'DUPLICATE_INCOME'
                                  ? '¿Cancelar esta liquidación? Se revierten el traspaso y la comisión, y la venta vuelve a registrarse como estaba (en su fecha).'
                                  : '¿Cancelar esta liquidación? Se revierten el traspaso y la comisión.',
                            confirmLabel: 'Cancelar liquidación',
                            danger: true,
                          })
                          if (ok) cancelMutation.mutate(item.id)
                        }}
                      >
                        Cancelar
                      </Button>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </Modal>
  )
}

function emptyForm(processor: FinancialAccount | null) {
  return {
    date: today(),
    gross_amount: '',
    fee_amount: '',
    reference: '',
    bank_account_id: processor?.settlement_account_id ?? '',
    fee_tax_rate: feeTaxOption(processor?.fee_tax_rate),
  }
}
