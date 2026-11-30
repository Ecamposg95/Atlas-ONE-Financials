/** Corregir un activo fijo (R2·HU-17.a).
 *
 *  Nombre, tipo, proveedor y notas se corrigen siempre. Costo, IVA, fecha,
 *  vida útil, rescate y cuenta sólo antes de la primera depreciación: el
 *  backend revierte la compra y la vuelve a registrar, y pide un motivo.
 */

import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { useContacts } from '@/lib/hooks'
import { toast } from '@/stores/toastStore'
import type { FixedAsset } from '@/types/api'

interface Option {
  value: string
  label: string
}

const FINANCIAL = [
  'acquisition_date',
  'cost',
  'tax_amount',
  'salvage_value',
  'useful_life_months',
  'financial_account_id',
] as const

function initialForm(asset: FixedAsset) {
  return {
    name: asset.name,
    category: asset.category,
    vendor_id: asset.vendor_id ?? '',
    notes: asset.notes ?? '',
    acquisition_date: asset.acquisition_date,
    cost: String(asset.cost),
    tax_amount: String(asset.tax_amount),
    salvage_value: String(asset.salvage_value),
    useful_life_months: String(asset.useful_life_months),
    financial_account_id: asset.financial_account_id ?? '',
  }
}

type Form = ReturnType<typeof initialForm>

function differs(field: keyof Form, form: Form, original: Form): boolean {
  const money = field === 'cost' || field === 'tax_amount' || field === 'salvage_value'
  if (money) return Number(form[field] || 0) !== Number(original[field] || 0)
  return form[field] !== original[field]
}

export function EditAssetModal({
  asset,
  categories,
  accountOptions,
  onClose,
  onSaved,
}: {
  asset: FixedAsset
  categories: Option[]
  accountOptions: Option[]
  onClose: () => void
  onSaved: () => void
}) {
  const original = initialForm(asset)
  const [form, setForm] = useState(original)
  const [reason, setReason] = useState('')
  const [error, setError] = useState<string | null>(null)
  const { data: vendors } = useContacts('vendors')
  const queryClient = useQueryClient()

  const locked = asset.financial_lock
  const changed = (Object.keys(form) as (keyof Form)[]).filter((field) => differs(field, form, original))
  const financialChanged = changed.some((field) => (FINANCIAL as readonly string[]).includes(field))
  const repost = changed.some((field) =>
    ['acquisition_date', 'cost', 'tax_amount', 'financial_account_id'].includes(field),
  )

  const save = useMutation({
    mutationFn: async () => {
      const payload: Record<string, unknown> = {}
      for (const field of changed) {
        const value = form[field]
        if (field === 'useful_life_months') payload[field] = Number(value)
        else if (field === 'vendor_id' || field === 'financial_account_id' || field === 'notes')
          payload[field] = value || null
        else if (field === 'tax_amount' || field === 'salvage_value') payload[field] = value || '0'
        else payload[field] = value
      }
      if (financialChanged) payload.reason = reason
      await api.patch(`/fixed-assets/${asset.id}`, payload)
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['history'] })
      toast(
        repost
          ? `Activo «${form.name}» corregido: la compra se volvió a registrar con los datos nuevos.`
          : `Activo «${form.name}» actualizado.`,
        'pos',
      )
      onSaved()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  return (
    <Modal title={`Editar activo · ${asset.name}`} open onClose={onClose}>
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
        <TextInput
          label="Nombre"
          value={form.name}
          onChange={(event) => setForm({ ...form, name: event.target.value })}
          required
        />
        <div className="grid gap-3 sm:grid-cols-2">
          <SelectInput
            label="Tipo"
            value={form.category}
            onChange={(event) => setForm({ ...form, category: event.target.value })}
            options={categories}
          />
          <SelectInput
            label="Proveedor (opcional)"
            value={form.vendor_id}
            onChange={(event) => setForm({ ...form, vendor_id: event.target.value })}
            options={[
              { value: '', label: 'Sin proveedor' },
              ...(vendors ?? []).map((vendor) => ({ value: vendor.id, label: vendor.name })),
            ]}
          />
        </div>
        <TextInput
          label="Notas (opcional)"
          placeholder="Dónde está, quién lo usa, número de serie…"
          value={form.notes}
          onChange={(event) => setForm({ ...form, notes: event.target.value })}
        />

        <div className="space-y-3 rounded border border-border p-3">
          <p className="text-xs text-muted">
            {locked ??
              'Si cambias costo, IVA, fecha o cuenta, la compra se revierte y se vuelve a registrar con los datos nuevos. El mes de la compra debe estar abierto.'}
          </p>
          <div className="grid gap-3 sm:grid-cols-2">
            <TextInput
              label="Costo sin IVA"
              type="number"
              step="0.01"
              value={form.cost}
              disabled={Boolean(locked)}
              onChange={(event) => setForm({ ...form, cost: event.target.value })}
              required
            />
            <TextInput
              label="IVA (opcional)"
              type="number"
              step="0.01"
              value={form.tax_amount}
              disabled={Boolean(locked)}
              onChange={(event) => setForm({ ...form, tax_amount: event.target.value })}
            />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <TextInput
              label="Fecha de compra"
              type="date"
              value={form.acquisition_date}
              disabled={Boolean(locked)}
              onChange={(event) => setForm({ ...form, acquisition_date: event.target.value })}
              required
            />
            <TextInput
              label="Meses de vida útil"
              type="number"
              value={form.useful_life_months}
              disabled={Boolean(locked)}
              onChange={(event) => setForm({ ...form, useful_life_months: event.target.value })}
              required
            />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <TextInput
              label="Valor de rescate (opcional)"
              type="number"
              step="0.01"
              value={form.salvage_value}
              disabled={Boolean(locked)}
              onChange={(event) => setForm({ ...form, salvage_value: event.target.value })}
            />
            <SelectInput
              label="¿Con qué lo pagaste?"
              value={form.financial_account_id}
              disabled={Boolean(locked)}
              onChange={(event) => setForm({ ...form, financial_account_id: event.target.value })}
              options={[{ value: '', label: 'Todavía no lo pago' }, ...accountOptions]}
            />
          </div>
          {financialChanged ? (
            <TextInput
              label="Motivo del cambio"
              placeholder="La factura dice otro monto"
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
