import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { formatDate, formatMoney, today } from '@/lib/format'
import { promptDialog } from '@/stores/dialogStore'
import { toast } from '@/stores/toastStore'
import type {
  EquityRegularization,
  EquityRegularizationPreview,
  FinancialAccount,
  LedgerAccount,
} from '@/types/api'

/** L4-5 · Regularizar una cuenta de dinero contra la cuenta de patrimonio que
 *  indique la contadora: una diferencia que es de la apertura, sin venta, gasto,
 *  depósito ni retiro, y sin mover meses cerrados. La póliza queda en el diario. */
export function EquityRegularizationModal({
  account,
  onClose,
}: {
  account: FinancialAccount | null
  onClose: () => void
}) {
  return (
    <Modal
      title={`Regularizar contra patrimonio · ${account?.name ?? ''}`}
      open={account !== null}
      onClose={onClose}
      size="lg"
    >
      {account ? <Regularization key={account.id} account={account} onClose={onClose} /> : null}
    </Modal>
  )
}

function Regularization({ account, onClose }: { account: FinancialAccount; onClose: () => void }) {
  const queryClient = useQueryClient()
  const balance = Number(account.current_balance)
  const [form, setForm] = useState({
    equity_account_id: '',
    amount: Math.abs(balance).toFixed(2),
    date: today(),
    reason: '',
  })
  const [error, setError] = useState<string | null>(null)
  const [preview, setPreview] = useState<EquityRegularizationPreview | null>(null)

  const { data: ledger } = useQuery({
    queryKey: ['ledger-accounts'],
    queryFn: async () => (await api.get<LedgerAccount[]>('/accounting/accounts')).data,
  })
  const equityAccounts = (ledger ?? []).filter(
    (item) => item.type === 'EQUITY' && item.parent_id !== null && item.active,
  )

  const { data: history } = useQuery({
    queryKey: ['equity-regularizations', account.id],
    queryFn: async () =>
      (await api.get<EquityRegularization[]>(`/accounts/${account.id}/equity-regularizations`)).data,
  })

  // Cualquier cambio invalida la vista previa: lo que se confirma es lo que se vio.
  useEffect(() => setPreview(null), [form.equity_account_id, form.amount, form.date])

  function body() {
    return {
      equity_account_id: form.equity_account_id,
      date: form.date,
      amount: form.amount === '' ? null : form.amount,
    }
  }

  function invalidate() {
    for (const key of ['accounts', 'dashboard', 'transactions', 'journal-entries', 'reports']) {
      void queryClient.invalidateQueries({ queryKey: [key] })
    }
    void queryClient.invalidateQueries({ queryKey: ['equity-regularizations', account.id] })
  }

  const previewMutation = useMutation({
    mutationFn: async () =>
      (await api.post<EquityRegularizationPreview>(`/accounts/${account.id}/equity-regularization/preview`, body()))
        .data,
    onSuccess: (data) => {
      setPreview(data)
      setError(null)
    },
    onError: (err) => {
      setPreview(null)
      setError(errorMessage(err))
    },
  })

  const createMutation = useMutation({
    mutationFn: async () =>
      (await api.post<EquityRegularization>(`/accounts/${account.id}/equity-regularizations`, {
        ...body(),
        reason: form.reason,
      })).data,
    onSuccess: (data) => {
      invalidate()
      toast(`Póliza ${data.folio} asentada: ${account.name} quedó regularizada.`)
      onClose()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const reverseMutation = useMutation({
    mutationFn: async (payload: { id: string; reason: string }) => {
      await api.post(`/accounts/${account.id}/equity-regularizations/${payload.id}/reverse`, {
        reason: payload.reason,
      })
    },
    onSuccess: () => {
      invalidate()
      setError(null)
      toast('Se deshizo la regularización con su póliza espejo.')
    },
    onError: (err) => setError(errorMessage(err)),
  })

  async function undo(item: EquityRegularization) {
    const reason = await promptDialog({
      title: `¿Deshacer la póliza ${item.folio}?`,
      message:
        'Se asienta la póliza espejo con fecha de hoy y el saldo de la cuenta regresa a como estaba. La póliza original se conserva en el diario.',
      confirmLabel: 'Deshacer',
      danger: true,
      inputLabel: 'Motivo',
      minLength: 10,
      maxLength: 400,
    })
    if (reason) reverseMutation.mutate({ id: item.id, reason })
  }

  const canPreview = form.equity_account_id !== '' && form.date !== ''
  const reasonOk = form.reason.trim().length >= 10

  return (
    <div className="space-y-6">
      <p className="text-sm text-muted">
        Si la contadora determina que el saldo de {account.name} (
        <span className="figures text-ink">{formatMoney(balance)}</span>) corresponde a la apertura, aquí se
        regulariza contra la cuenta de patrimonio que ella indique. No se registra como venta ni gasto, no simula un
        depósito ni un retiro y no toca meses cerrados. La póliza queda en el diario y en el historial.
      </p>

      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault()
          if (preview) createMutation.mutate()
          else previewMutation.mutate()
        }}
      >
        <div className="grid gap-4 sm:grid-cols-3">
          <SelectInput
            label="Cuenta de patrimonio"
            required
            placeholder="Elige la cuenta"
            options={equityAccounts.map((item) => ({ value: item.id, label: `${item.code} ${item.name}` }))}
            value={form.equity_account_id}
            onChange={(event) => setForm({ ...form, equity_account_id: event.target.value })}
          />
          <TextInput
            label="Monto"
            type="number"
            min="0.01"
            step="0.01"
            hint="Por omisión, todo el saldo"
            value={form.amount}
            onChange={(event) => setForm({ ...form, amount: event.target.value })}
          />
          <TextInput
            label="Fecha"
            type="date"
            required
            max={today()}
            value={form.date}
            onChange={(event) => setForm({ ...form, date: event.target.value })}
          />
        </div>
        <TextInput
          label="Motivo"
          required
          hint="Va en la póliza y en el historial (al menos 10 letras)"
          placeholder="La contadora determinó que la diferencia es de la apertura"
          value={form.reason}
          onChange={(event) => setForm({ ...form, reason: event.target.value })}
        />

        {preview ? (
          <div className="panel space-y-3 p-4">
            <p className="text-sm text-ink">{preview.explanation}</p>
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-xs text-muted">
                  <th className="pb-1 font-medium">Cuenta</th>
                  <th className="pb-1 text-right font-medium">Cargo</th>
                  <th className="pb-1 text-right font-medium">Abono</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {preview.lines.map((line) => (
                  <tr key={line.code}>
                    <td className="py-1.5">
                      <span className="figures text-muted">{line.code}</span> {line.name}
                    </td>
                    <td className="figures py-1.5 text-right">
                      {Number(line.debit) ? formatMoney(line.debit) : ''}
                    </td>
                    <td className="figures py-1.5 text-right">
                      {Number(line.credit) ? formatMoney(line.credit) : ''}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="text-xs text-muted">
              {formatDate(preview.date)} · saldo de {account.name}:{' '}
              <span className="figures text-ink">{formatMoney(preview.balance_before)}</span> →{' '}
              <span className="figures text-ink">{formatMoney(preview.balance_after)}</span>
            </p>
          </div>
        ) : null}

        {error ? <p className="text-sm text-neg">{error}</p> : null}

        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancelar
          </Button>
          {preview ? (
            <Button type="submit" disabled={createMutation.isPending || !reasonOk}>
              {createMutation.isPending ? 'Asentando…' : 'Asentar póliza'}
            </Button>
          ) : (
            <Button type="submit" variant="secondary" disabled={previewMutation.isPending || !canPreview}>
              {previewMutation.isPending ? 'Calculando…' : 'Ver la póliza'}
            </Button>
          )}
        </div>
      </form>

      {history && history.length > 0 ? (
        <section className="space-y-2 border-t border-border pt-4">
          <h3 className="text-sm font-semibold text-ink">Regularizaciones de esta cuenta</h3>
          <ul className="divide-y divide-border text-sm">
            {history.map((item) => (
              <li key={item.id} className="flex items-center justify-between gap-3 py-2">
                <span className="min-w-0">
                  <span className="text-ink">
                    {item.folio} · {formatDate(item.date)} · contra {item.equity_code}
                  </span>
                  {item.reversed ? (
                    <span className="block text-xs text-muted">Deshecha con {item.reversal_folio}</span>
                  ) : null}
                </span>
                <span className="flex items-center gap-3">
                  <span className="figures text-ink">{formatMoney(item.delta)}</span>
                  {!item.reversed ? (
                    <button
                      type="button"
                      className="text-xs text-muted underline-offset-2 hover:text-ink hover:underline"
                      disabled={reverseMutation.isPending}
                      onClick={() => void undo(item)}
                    >
                      Deshacer
                    </button>
                  ) : null}
                </span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  )
}
