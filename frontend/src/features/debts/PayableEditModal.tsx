/** R3-04: editar una cuenta por pagar.
 *
 *  Monto y fecha cambian la contabilidad: el registro original se revierte en
 *  su fecha y se registra de nuevo con los datos corregidos (los pagos no se
 *  tocan), y piden motivo. Proveedor, concepto, referencia, vencimiento y notas
 *  sólo cambian el dato.
 */

import { useEffect, useMemo, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { formatDate, formatMoney } from '@/lib/format'
import type { Contact, PayableDebt, PayableUpdate } from '@/types/api'

interface FormState {
  description: string
  amount: string
  date: string
  due_date: string
  vendor_id: string
  reference: string
  notes: string
  reason: string
}

function fromDebt(debt: PayableDebt): FormState {
  return {
    description: debt.description,
    amount: Number(debt.amount).toFixed(2),
    date: debt.date,
    due_date: debt.due_date,
    vendor_id: debt.vendor_id ?? '',
    reference: debt.reference ?? '',
    notes: debt.notes ?? '',
    reason: '',
  }
}

/** Sólo lo que cambió: un campo igual no se manda. */
function changesOf(form: FormState, debt: PayableDebt): PayableUpdate {
  const changes: PayableUpdate = {}
  const description = form.description.trim()
  if (description && description !== debt.description) changes.description = description
  if (form.amount && Number(form.amount) !== Number(debt.amount)) changes.amount = form.amount
  if (form.date && form.date !== debt.date) changes.date = form.date
  if (form.due_date && form.due_date !== debt.due_date) changes.due_date = form.due_date
  if (form.vendor_id && form.vendor_id !== debt.vendor_id) changes.vendor_id = form.vendor_id
  if (form.reference.trim() !== (debt.reference ?? '')) changes.reference = form.reference.trim() || null
  if (form.notes.trim() !== (debt.notes ?? '')) changes.notes = form.notes.trim() || null
  return changes
}

export function PayableEditModal({
  debt,
  vendors,
  open,
  onClose,
  onSaved,
}: {
  debt: PayableDebt
  vendors: Contact[]
  open: boolean
  onClose: () => void
  onSaved: () => void
}) {
  const [form, setForm] = useState(() => fromDebt(debt))
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    if (open) {
      setForm(fromDebt(debt))
      setError(null)
    }
  }, [open, debt])

  const changes = useMemo(() => changesOf(form, debt), [form, debt])
  const reposts = changes.amount !== undefined || changes.date !== undefined
  const paid = Number(debt.amount_paid)
  const belowPaid = form.amount !== '' && Number(form.amount) < paid
  const reasonMissing = reposts && form.reason.trim().length < 3
  const nothing = Object.keys(changes).length === 0

  const save = useMutation({
    mutationFn: async () => {
      const body: PayableUpdate = { ...changes }
      if (form.reason.trim()) body.reason = form.reason.trim()
      await api.patch(`/payables/${debt.id}`, body)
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

  return (
    <Modal title="Editar cuenta por pagar" open={open} onClose={onClose}>
      <form
        className="space-y-3"
        onSubmit={(event) => {
          event.preventDefault()
          if (nothing || belowPaid || reasonMissing) return
          save.mutate()
        }}
      >
        <TextInput label="Concepto" value={form.description} onChange={set('description')} maxLength={500} required />
        <SelectInput
          label="Proveedor"
          value={form.vendor_id}
          onChange={set('vendor_id')}
          options={vendors.map((vendor) => ({ value: vendor.id, label: vendor.name }))}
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
            hint={paid > 0 ? `Ya pagaste ${formatMoney(debt.amount_paid)}: no puede ser menor.` : undefined}
            required
          />
          <TextInput label="Fecha de registro" type="date" value={form.date} onChange={set('date')} required />
          <TextInput label="Vence" type="date" value={form.due_date} onChange={set('due_date')} required />
          <TextInput
            label="Folio de la factura (opcional)"
            value={form.reference}
            onChange={set('reference')}
            maxLength={100}
          />
        </div>
        <TextInput label="Notas (opcional)" value={form.notes} onChange={set('notes')} maxLength={1000} />

        {reposts ? (
          <div className="space-y-3 rounded-lg border border-border bg-surface-2/60 px-3 py-2.5 text-sm">
            <p className="text-muted">
              El registro del {formatDate(debt.date)} por {formatMoney(debt.amount)} se revierte en esa fecha y se
              registra de nuevo
              {changes.amount !== undefined ? ` por ${formatMoney(form.amount)}` : ''}
              {changes.date !== undefined ? ` con fecha ${formatDate(form.date)}` : ''}. El IVA se recalcula con la
              misma tasa. Tus pagos no cambian.
            </p>
            <TextInput
              label="Motivo de la corrección"
              value={form.reason}
              onChange={set('reason')}
              placeholder="La factura dice otro monto"
              minLength={3}
              maxLength={500}
              hint="Queda en el historial junto con quién hizo el cambio."
              required
            />
          </div>
        ) : null}

        {belowPaid ? (
          <p className="text-sm text-neg">
            El monto no puede ser menor a lo ya pagado ({formatMoney(debt.amount_paid)}). Si sobra un pago, reviértelo
            primero.
          </p>
        ) : null}
        {error ? <p className="text-sm text-neg">{error}</p> : null}

        <div className="flex justify-end gap-2 pt-1">
          <Button type="button" variant="ghost" onClick={onClose}>
            Regresar
          </Button>
          <Button type="submit" disabled={nothing || belowPaid || reasonMissing || save.isPending}>
            {save.isPending ? 'Guardando…' : 'Guardar cambios'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}
