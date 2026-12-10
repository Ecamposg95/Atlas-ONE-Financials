/** Corregir un préstamo (R2·HU-17.a).
 *
 *  Acreedor, concepto, día de pago y notas se corrigen siempre. Monto, tasa,
 *  plazo, fecha y cuenta sólo mientras no haya pagos: el backend revierte el
 *  alta y la vuelve a registrar, y pide un motivo.
 */

import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { toast } from '@/stores/toastStore'
import type { Loan } from '@/types/api'
import { LoanTreatmentFields } from './LoanTreatmentFields'

interface Option {
  value: string
  label: string
}

const FINANCIAL = ['principal', 'annual_rate', 'term_months', 'start_date', 'financial_account_id']

function initialForm(loan: Loan) {
  return {
    lender: loan.lender,
    description: loan.description,
    notes: loan.notes ?? '',
    payment_day: String(loan.payment_day),
    principal: String(loan.principal),
    annual_rate: String(loan.annual_rate),
    term_months: String(loan.term_months),
    start_date: loan.start_date,
    financial_account_id: loan.financial_account_id ?? '',
    contract_folio: loan.contract_folio ?? '',
    interest_vat_mode: String(loan.interest_vat_mode ?? 'NONE'),
    interest_vat_rate: String(loan.interest_vat_rate ?? '0.16'),
    insurance_mode: String(loan.insurance_mode ?? 'NONE'),
    insurance_amount: String(loan.insurance_amount ?? '0'),
  }
}

type Form = ReturnType<typeof initialForm>

function differs(field: keyof Form, form: Form, original: Form): boolean {
  if (['principal', 'annual_rate', 'interest_vat_rate', 'insurance_amount'].includes(field))
    return Number(form[field] || 0) !== Number(original[field] || 0)
  return form[field] !== original[field]
}

export function EditLoanModal({
  loan,
  accountOptions,
  onClose,
  onSaved,
}: {
  loan: Loan
  accountOptions: Option[]
  onClose: () => void
  onSaved: () => void
}) {
  const original = initialForm(loan)
  const [form, setForm] = useState(original)
  const [reason, setReason] = useState('')
  const [error, setError] = useState<string | null>(null)
  const queryClient = useQueryClient()

  const locked = loan.financial_lock
  const changed = (Object.keys(form) as (keyof Form)[]).filter((field) => differs(field, form, original))
  const financialChanged = changed.some((field) => FINANCIAL.includes(field))
  const repost = changed.some((field) => ['principal', 'start_date', 'financial_account_id'].includes(field))

  const save = useMutation({
    mutationFn: async () => {
      const payload: Record<string, unknown> = {}
      for (const field of changed) {
        const value = form[field]
        if (field === 'payment_day' || field === 'term_months') payload[field] = Number(value)
        else if (field === 'financial_account_id' || field === 'notes' || field === 'contract_folio')
          payload[field] = value || null
        else payload[field] = value
      }
      if (financialChanged) payload.reason = reason
      await api.patch(`/loans/${loan.id}`, payload)
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['history'] })
      toast(
        repost
          ? `Préstamo de ${form.lender} corregido: el alta se volvió a registrar con los datos nuevos.`
          : `Préstamo de ${form.lender} actualizado.`,
        'pos',
      )
      onSaved()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  return (
    <Modal title={`Editar préstamo · ${loan.lender}`} open onClose={onClose}>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          if (changed.length === 0) {
            onClose()
            return
          }
          save.mutate()
        }}
        className="space-y-3"
      >
        {error ? <p className="text-sm text-neg">{error}</p> : null}
        <div className="grid gap-3 sm:grid-cols-2">
          <TextInput
            label="¿Quién te prestó?"
            value={form.lender}
            onChange={(event) => setForm({ ...form, lender: event.target.value })}
            required
          />
          <TextInput
            label="Día de pago"
            type="number"
            min={1}
            max={28}
            value={form.payment_day}
            onChange={(event) => setForm({ ...form, payment_day: event.target.value })}
            required
          />
        </div>
        <TextInput
          label="¿Para qué?"
          value={form.description}
          onChange={(event) => setForm({ ...form, description: event.target.value })}
          required
        />
        <TextInput
          label="Notas (opcional)"
          value={form.notes}
          onChange={(event) => setForm({ ...form, notes: event.target.value })}
        />
        <LoanTreatmentFields
          value={form}
          onChange={(next) => setForm({ ...form, ...next })}
        />
        <p className="text-xs text-muted">
          El IVA y el seguro se pueden cambiar siempre: aplican a los pagos que vengan, los ya
          registrados conservan el suyo.
        </p>

        <div className="space-y-3 rounded border border-border p-3">
          <p className="text-xs text-muted">
            {locked ??
              'Si cambias monto, fecha o cuenta, el alta del préstamo se revierte y se vuelve a registrar con los datos nuevos. El mes del alta debe estar abierto.'}
          </p>
          <div className="grid gap-3 sm:grid-cols-2">
            <TextInput
              label="Monto prestado"
              type="number"
              step="0.01"
              value={form.principal}
              disabled={Boolean(locked)}
              onChange={(event) => setForm({ ...form, principal: event.target.value })}
              required
            />
            <TextInput
              label="Tasa anual (0.24 = 24%)"
              type="number"
              step="0.0001"
              value={form.annual_rate}
              disabled={Boolean(locked)}
              onChange={(event) => setForm({ ...form, annual_rate: event.target.value })}
              required
            />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <TextInput
              label="Plazo en meses"
              type="number"
              value={form.term_months}
              disabled={Boolean(locked)}
              onChange={(event) => setForm({ ...form, term_months: event.target.value })}
              required
            />
            <TextInput
              label="Primer pago desde"
              type="date"
              value={form.start_date}
              disabled={Boolean(locked)}
              onChange={(event) => setForm({ ...form, start_date: event.target.value })}
              required
            />
          </div>
          <SelectInput
            label="¿A qué cuenta entró el dinero?"
            value={form.financial_account_id}
            disabled={Boolean(locked)}
            onChange={(event) => setForm({ ...form, financial_account_id: event.target.value })}
            options={[{ value: '', label: 'No entró a una cuenta' }, ...accountOptions]}
          />
          {financialChanged ? (
            <TextInput
              label="Motivo del cambio"
              placeholder="El contrato firmado dice otra tasa"
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              hint="Queda en la bitácora junto con los valores anteriores."
              required
            />
          ) : null}
        </div>

        <div className="flex justify-end gap-2 pt-1">
          <Button variant="ghost" onClick={onClose}>
            Cancelar
          </Button>
          <Button type="submit" disabled={save.isPending}>
            {save.isPending ? 'Guardando…' : 'Guardar cambios'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}
