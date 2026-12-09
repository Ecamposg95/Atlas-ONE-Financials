/** G6a (L3-1): corregir una cuenta por cobrar sin cancelarla.
 *
 *  Fecha, monto e IVA cambian la contabilidad: el registro original se revierte
 *  en su fecha y se registra de nuevo con los datos corregidos (los cobros no
 *  se tocan). Piden motivo y, antes de guardar, la vista previa de las pólizas.
 *  Cliente, concepto, vencimiento y notas sólo cambian el dato.
 */

import { useEffect, useMemo, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { PreviewPanel } from '@/features/operations/OperationDetailModal'
import { formatDate, formatMoney } from '@/lib/format'
import { TAX_RATES } from '@/lib/taxes'
import type { Contact, CorrectionPreview, Debt, ReceivableUpdate } from '@/types/api'

interface FormState {
  description: string
  customer_id: string
  amount: string
  tax_rate: string
  date: string
  due_date: string
  notes: string
  reason: string
}

function rateValue(rate: string): string {
  return TAX_RATES.find((option) => Number(option.value) === Number(rate))?.value ?? '0'
}

function fromDebt(debt: Debt): FormState {
  return {
    description: debt.description,
    customer_id: debt.customer_id ?? '',
    amount: Number(debt.amount).toFixed(2),
    tax_rate: rateValue(debt.tax_rate),
    date: debt.date,
    due_date: debt.due_date,
    notes: debt.notes ?? '',
    reason: '',
  }
}

/** Sólo lo que cambió: un campo igual no se manda. */
function changesOf(form: FormState, debt: Debt): ReceivableUpdate {
  const changes: ReceivableUpdate = {}
  const description = form.description.trim()
  if (description && description !== debt.description) changes.description = description
  if (form.customer_id && form.customer_id !== debt.customer_id) changes.customer_id = form.customer_id
  if (form.amount && Number(form.amount) !== Number(debt.amount)) changes.amount = form.amount
  if (Number(form.tax_rate) !== Number(debt.tax_rate)) changes.tax_rate = form.tax_rate
  if (form.date && form.date !== debt.date) changes.date = form.date
  if (form.due_date && form.due_date !== debt.due_date) changes.due_date = form.due_date
  if (form.notes.trim() !== (debt.notes ?? '')) changes.notes = form.notes.trim() || null
  return changes
}

export function ReceivableCorrectModal({
  debt,
  customers,
  open,
  onClose,
  onSaved,
}: {
  debt: Debt
  customers: Contact[]
  open: boolean
  onClose: () => void
  onSaved: () => void
}) {
  const [form, setForm] = useState(() => fromDebt(debt))
  const [error, setError] = useState<string | null>(null)
  const [preview, setPreview] = useState<{ key: string; data: CorrectionPreview } | null>(null)
  useEffect(() => {
    if (open) {
      setForm(fromDebt(debt))
      setError(null)
      setPreview(null)
    }
  }, [open, debt])

  const changes = useMemo(() => changesOf(form, debt), [form, debt])
  const reposts = changes.amount !== undefined || changes.date !== undefined || changes.tax_rate !== undefined
  const collected = Number(debt.amount_paid)
  const belowCollected = form.amount !== '' && Number(form.amount) < collected
  const reasonMissing = reposts && form.reason.trim().length < 3
  const nothing = Object.keys(changes).length === 0
  const key = JSON.stringify(changes)
  const previewFresh = preview !== null && preview.key === key

  const body = (): ReceivableUpdate => {
    const payload: ReceivableUpdate = { ...changes }
    if (form.reason.trim()) payload.reason = form.reason.trim()
    return payload
  }

  const showPreview = useMutation({
    mutationFn: async () =>
      (await api.post<CorrectionPreview>(`/receivables/${debt.id}/correction-preview`, body())).data,
    onSuccess: (data) => {
      setError(null)
      setPreview({ key, data })
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const save = useMutation({
    mutationFn: async () => {
      await api.patch(`/receivables/${debt.id}`, body())
    },
    onSuccess: () => {
      onSaved()
      onClose()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const set = (field: keyof FormState) => (event: { target: { value: string } }) => {
    setError(null)
    setForm((current) => ({ ...current, [field]: event.target.value }))
  }

  const blocked = nothing || belowCollected || reasonMissing
  const busy = showPreview.isPending || save.isPending

  return (
    <Modal title="Corregir cuenta por cobrar" open={open} onClose={onClose}>
      <form
        className="space-y-3"
        onSubmit={(event) => {
          event.preventDefault()
          if (blocked) return
          // Lo contable se ve antes de guardarse.
          if (reposts && !previewFresh) showPreview.mutate()
          else save.mutate()
        }}
      >
        <TextInput label="Concepto" value={form.description} onChange={set('description')} maxLength={500} required />
        <SelectInput
          label="Cliente"
          value={form.customer_id}
          onChange={set('customer_id')}
          options={customers.map((customer) => ({ value: customer.id, label: customer.name }))}
          required
        />
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <TextInput
            label="Monto total (con IVA)"
            type="number"
            inputMode="decimal"
            min="0.01"
            step="0.01"
            value={form.amount}
            onChange={set('amount')}
            hint={collected > 0 ? `Ya cobraste ${formatMoney(debt.amount_paid)}: no puede ser menor.` : undefined}
            required
          />
          <SelectInput label="IVA" value={form.tax_rate} onChange={set('tax_rate')} options={TAX_RATES} />
          <TextInput label="Fecha de emisión" type="date" value={form.date} onChange={set('date')} required />
          <TextInput label="Vence" type="date" value={form.due_date} onChange={set('due_date')} required />
        </div>
        <TextInput label="Notas (opcional)" value={form.notes} onChange={set('notes')} maxLength={1000} />

        {reposts ? (
          <div className="space-y-3 rounded-lg border border-border bg-surface-2/60 px-3 py-2.5 text-sm">
            <p className="text-muted">
              El registro del {formatDate(debt.date)} por {formatMoney(debt.amount)} se revierte en esa fecha y se
              registra de nuevo
              {changes.amount !== undefined ? ` por ${formatMoney(form.amount)}` : ''}
              {changes.date !== undefined ? ` con fecha ${formatDate(form.date)}` : ''}, con folio del mes de esa
              fecha. Tus cobros no cambian.
            </p>
            <TextInput
              label="Motivo de la corrección"
              value={form.reason}
              onChange={set('reason')}
              placeholder="Los folios son de noviembre"
              minLength={3}
              maxLength={500}
              hint="Queda en el historial junto con quién hizo el cambio."
              required
            />
          </div>
        ) : null}

        {previewFresh && preview ? <PreviewPanel preview={preview.data} noun="cuenta" /> : null}

        {belowCollected ? (
          <p className="text-sm text-neg">
            El monto no puede ser menor a lo ya cobrado ({formatMoney(debt.amount_paid)}). Si sobra un cobro,
            reviértelo primero.
          </p>
        ) : null}
        {error ? <p className="text-sm text-neg">{error}</p> : null}

        <div className="flex justify-end gap-2 pt-1">
          <Button type="button" variant="ghost" onClick={onClose}>
            Regresar
          </Button>
          <Button type="submit" disabled={blocked || busy}>
            {busy
              ? 'Un momento…'
              : reposts && !previewFresh
                ? 'Ver cómo quedaría'
                : reposts
                  ? 'Confirmar corrección'
                  : 'Guardar cambios'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}
