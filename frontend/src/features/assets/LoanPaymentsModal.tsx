/** Pagos de un préstamo (L4-7): desglose de cada cuota, revertir un pago con
 *  póliza espejo, cancelar el préstamo y devengar el seguro anticipado. */

import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { formatDate, formatMoney } from '@/lib/format'
import { toast } from '@/stores/toastStore'
import type { Loan, LoanPayment, Page } from '@/types/api'

function lastClosedMonth(): { year: number; month: number; label: string } {
  const now = new Date()
  const end = new Date(now.getFullYear(), now.getMonth(), 0)
  return {
    year: end.getFullYear(),
    month: end.getMonth() + 1,
    label: end.toLocaleDateString('es-MX', { month: 'long', year: 'numeric' }),
  }
}

export function LoanPaymentsModal({
  loan,
  canAccounting,
  onClose,
  onChanged,
}: {
  loan: Loan
  canAccounting: boolean
  onClose: () => void
  onChanged: () => void
}) {
  const [target, setTarget] = useState<LoanPayment | 'cancel' | null>(null)
  const [reason, setReason] = useState('')
  const [error, setError] = useState<string | null>(null)
  const month = lastClosedMonth()

  const payments = useQuery({
    queryKey: ['loans', 'payments', loan.id],
    queryFn: async () => (await api.get<Page<LoanPayment>>(`/loans/${loan.id}/payments`)).data,
  })

  const act = useMutation({
    mutationFn: async () => {
      if (target === 'cancel') await api.post(`/loans/${loan.id}/cancel`, { reason })
      else if (target) await api.post(`/loans/${loan.id}/payments/${target.id}/reverse`, { reason })
    },
    onSuccess: () => {
      toast(target === 'cancel' ? 'Préstamo cancelado con su póliza espejo.' : 'Pago revertido con su póliza espejo.', 'pos')
      setTarget(null)
      setReason('')
      setError(null)
      void payments.refetch()
      onChanged()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const accrue = useMutation({
    mutationFn: async () =>
      (await api.post(`/loans/${loan.id}/insurance-accruals`, { year: month.year, month: month.month })).data,
    onSuccess: () => {
      toast(`Seguro de ${month.label} devengado.`, 'pos')
      onChanged()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const items = payments.data?.items ?? []
  const hasActive = items.some((item) => item.status === 'ACTIVE')
  const prepaid = Number(loan.prepaid_insurance ?? 0)

  return (
    <Modal title={`Pagos · ${loan.lender}`} open onClose={onClose}>
      <div className="space-y-3">
        {error ? <p className="text-sm text-neg">{error}</p> : null}
        {loan.contract_folio ? <p className="text-xs text-muted">Contrato {loan.contract_folio}</p> : null}
        {items.length === 0 ? (
          <p className="text-sm text-muted">Todavía no hay pagos registrados.</p>
        ) : (
          <div className="max-h-72 overflow-y-auto">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-surface">
                <tr className="text-[11px] uppercase tracking-wider text-muted">
                  <th className="pb-1.5 text-left font-semibold">Cuota</th>
                  <th className="pb-1.5 text-right font-semibold">Capital</th>
                  <th className="pb-1.5 text-right font-semibold">Interés</th>
                  <th className="pb-1.5 text-right font-semibold">IVA</th>
                  <th className="pb-1.5 text-right font-semibold">Seguro</th>
                  <th className="pb-1.5 text-right font-semibold">Total</th>
                  <th />
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {items.map((item) => (
                  <tr key={item.id} className={item.status === 'REVERSED' ? 'text-muted line-through' : ''}>
                    <td className="whitespace-nowrap py-1.5">
                      {item.installment_number ? `#${item.installment_number} · ` : ''}
                      {formatDate(item.date)}
                    </td>
                    <td className="figures py-1.5 text-right">{formatMoney(item.principal_part)}</td>
                    <td className="figures py-1.5 text-right">{formatMoney(item.interest_part)}</td>
                    <td className="figures py-1.5 text-right">{formatMoney(item.interest_vat)}</td>
                    <td className="figures py-1.5 text-right">{formatMoney(item.insurance)}</td>
                    <td className="figures py-1.5 text-right">{formatMoney(item.amount)}</td>
                    <td className="py-1.5 text-right">
                      {canAccounting && item.status === 'ACTIVE' ? (
                        <Button
                          variant="ghost"
                          className="px-2! py-1! text-xs"
                          onClick={() => {
                            setTarget(item)
                            setError(null)
                          }}
                        >
                          Revertir
                        </Button>
                      ) : item.status === 'REVERSED' ? (
                        <span className="text-xs no-underline">Revertido</span>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {canAccounting && loan.insurance_mode === 'PREPAID' && prepaid > 0 ? (
          <div className="flex items-center justify-between gap-2 rounded border border-border p-3">
            <p className="text-xs text-muted">
              Seguro anticipado por devengar: <span className="figures">{formatMoney(prepaid)}</span>
            </p>
            <Button
              variant="secondary"
              className="px-2.5! py-1! text-xs"
              disabled={accrue.isPending}
              onClick={() => accrue.mutate()}
            >
              Devengar seguro de {month.label}
            </Button>
          </div>
        ) : null}

        {target ? (
          <form
            className="space-y-2 rounded border border-border p-3"
            onSubmit={(event) => {
              event.preventDefault()
              act.mutate()
            }}
          >
            <p className="text-sm">
              {target === 'cancel'
                ? 'Se registra la póliza espejo del alta en su fecha; nada se borra.'
                : `Se revierte el pago del ${formatDate(target.date)} con su póliza espejo en esa fecha; la deuda regresa ${formatMoney(target.principal_part)}.`}
            </p>
            <TextInput
              label="Motivo"
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              hint="Queda en la bitácora."
              required
              minLength={5}
            />
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={() => setTarget(null)}>
                No
              </Button>
              <Button type="submit" disabled={act.isPending}>
                {target === 'cancel' ? 'Cancelar préstamo' : 'Revertir pago'}
              </Button>
            </div>
          </form>
        ) : canAccounting && loan.status !== 'CANCELLED' ? (
          <div className="flex justify-end">
            <Button
              variant="ghost"
              className="px-2! py-1! text-xs"
              disabled={hasActive}
              title={hasActive ? 'Revierte primero los pagos' : undefined}
              onClick={() => {
                setTarget('cancel')
                setError(null)
              }}
            >
              Cancelar préstamo
            </Button>
          </div>
        ) : null}
      </div>
    </Modal>
  )
}
