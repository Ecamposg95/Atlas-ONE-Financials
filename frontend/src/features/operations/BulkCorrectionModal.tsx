/** R2·HU-04 y R2·HU-04.b: la misma corrección a varios gastos o ingresos.
 *
 *  Primero la vista previa (el servidor aplica todo y lo deshace), luego se
 *  aplica. Cada operación se juzga con las reglas de la corrección individual:
 *  los que no pasan (mes cerrado, cancelado, IVA que no cuadra) se listan con
 *  su motivo y no detienen a los demás. */

import { useState } from 'react'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { categoryOptions } from '@/lib/categories'
import { formatDate, formatMoney } from '@/lib/format'
import { TAX_OPTIONS } from '@/lib/taxes'

interface Option {
  id: string
  name: string
}

interface BulkItem {
  id: string
  date?: string
  description?: string
  amount?: string
  outcome: 'updated' | 'unchanged' | 'rejected'
  detail: string | null
}

interface BulkResult {
  dry_run: boolean
  updated: number
  unchanged: number
  rejected: number
  items: BulkItem[]
}

const KEEP = ''
const CLEAR = '__none__'

// Lo que cambia entre gastos e ingresos: ruta, contraparte y palabras.
const KINDS = {
  expense: {
    endpoint: '/expenses/bulk-update',
    contactField: 'vendor_id',
    contactLabel: 'Proveedor',
    noContact: 'Sin proveedor',
    singular: 'gasto',
    plural: 'gastos',
    paid: 'pagado',
  },
  income: {
    endpoint: '/income/bulk-update',
    contactField: 'customer_id',
    contactLabel: 'Cliente',
    noContact: 'Sin cliente',
    singular: 'ingreso',
    plural: 'ingresos',
    paid: 'cobrado',
  },
} as const

const EMPTY_FORM = { category_id: KEEP, tax_treatment: KEEP, contact_id: KEEP, project_id: KEEP }

export function BulkCorrectionModal({
  open,
  kind,
  ids,
  categories,
  contacts,
  projects,
  onClose,
  onApplied,
}: {
  open: boolean
  kind: 'expense' | 'income'
  ids: string[]
  categories: Option[]
  /** Proveedores (gastos) o clientes (ingresos). */
  contacts: Option[]
  projects: Option[]
  onClose: () => void
  onApplied: () => void
}) {
  const words = KINDS[kind]
  const [form, setForm] = useState(EMPTY_FORM)
  const [reason, setReason] = useState('')
  const [preview, setPreview] = useState<BulkResult | null>(null)
  const [result, setResult] = useState<BulkResult | null>(null)
  const [busy, setBusy] = useState(false)
  // Abraham (10-dic): cambiar el IVA de un mes anterior se confirma con la contadora.
  const [confirmPriorMonth, setConfirmPriorMonth] = useState(false)
  const [error, setError] = useState<string | null>(null)

  function changes(): Record<string, string | null> {
    const out: Record<string, string | null> = {}
    for (const [field, value] of Object.entries(form)) {
      if (value === KEEP) continue
      if (field === 'tax_treatment') {
        // R3-03: tasa y tratamiento juntos, "0.16|TAXED".
        const [rate, treatment] = value.split('|')
        out.tax_rate = rate
        out.tax_treatment = treatment
        continue
      }
      out[field === 'contact_id' ? words.contactField : field] = value === CLEAR ? null : value
    }
    return out
  }

  function reset() {
    setForm(EMPTY_FORM)
    setReason('')
    setConfirmPriorMonth(false)
    setPreview(null)
    setResult(null)
    setError(null)
  }

  function close() {
    if (busy) return
    const applied = result !== null
    reset()
    onClose()
    if (applied) onApplied()
  }

  async function run(dryRun: boolean) {
    setBusy(true)
    setError(null)
    try {
      const response = await api.post<BulkResult>(
        words.endpoint,
        {
          ids,
          changes: { ...changes(), ...(confirmPriorMonth ? { confirm_prior_month_tax: true } : {}) },
          reason: reason.trim(),
          dry_run: dryRun,
        },
        { timeout: 120_000 },
      )
      if (dryRun) setPreview(response.data)
      else setResult(response.data)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const nothingChosen = Object.keys(changes()).length === 0
  const shown = result ?? preview
  const rejected = shown?.items.filter((item) => item.outcome === 'rejected') ?? []

  return (
    <Modal
      title={`Corregir ${ids.length} ${ids.length === 1 ? words.singular : words.plural}`}
      open={open}
      onClose={close}
    >
      {result ? (
        <div className="space-y-4 text-sm">
          <Summary result={result} applied />
          <RejectedList items={rejected} fallback={words.singular} />
          <div className="flex justify-end">
            <Button onClick={close}>Listo</Button>
          </div>
        </div>
      ) : (
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault()
            void run(preview === null)
          }}
        >
          <p className="text-sm text-muted">
            Sólo se cambia lo que elijas; lo demás se queda igual. Monto, fecha y cuenta no se corrigen en
            lote. En un {words.singular} {words.paid}, cambiar la categoría o el IVA registra su póliza de
            reclasificación (el total y el dinero no cambian). Con retenciones, el IVA se corrige uno por uno
            desde «Corregir», para revisar las retenciones; con CFDI timbrado no se cambia.
          </p>
          <div className="grid gap-3 sm:grid-cols-2">
            <SelectInput
              label="Categoría"
              options={[{ value: KEEP, label: 'No cambiar' }, ...categoryOptions(categories)]}
              value={form.category_id}
              onChange={(event) => {
                setForm({ ...form, category_id: event.target.value })
                setPreview(null)
              }}
            />
            <SelectInput
              label="IVA"
              options={[{ value: KEEP, label: 'No cambiar' }, ...TAX_OPTIONS]}
              value={form.tax_treatment}
              onChange={(event) => {
                setForm({ ...form, tax_treatment: event.target.value })
                setPreview(null)
              }}
            />
            <SelectInput
              label={words.contactLabel}
              options={[
                { value: KEEP, label: 'No cambiar' },
                { value: CLEAR, label: words.noContact },
                ...contacts.map((c) => ({ value: c.id, label: c.name })),
              ]}
              value={form.contact_id}
              onChange={(event) => {
                setForm({ ...form, contact_id: event.target.value })
                setPreview(null)
              }}
            />
            {projects.length > 0 ? (
              <SelectInput
                label="Proyecto"
                options={[
                  { value: KEEP, label: 'No cambiar' },
                  { value: CLEAR, label: 'Sin proyecto' },
                  ...projects.map((p) => ({ value: p.id, label: p.name })),
                ]}
                value={form.project_id}
                onChange={(event) => {
                  setForm({ ...form, project_id: event.target.value })
                  setPreview(null)
                }}
              />
            ) : null}
          </div>
          {form.tax_treatment !== KEEP ? (
            <label className="flex cursor-pointer items-start gap-2 text-sm">
              <input
                type="checkbox"
                checked={confirmPriorMonth}
                onChange={(event) => {
                  setConfirmPriorMonth(event.target.checked)
                  setPreview(null)
                }}
                className="mt-0.5 h-4 w-4 accent-[hsl(var(--accent))]"
              />
              <span>
                Si alguno es de un mes anterior, ya confirmé con la contadora si el cambio de IVA requiere
                complementaria.
              </span>
            </label>
          ) : null}
          <TextInput
            label="Motivo"
            hint={`Queda en el historial de cada ${words.singular}.`}
            required
            minLength={3}
            maxLength={500}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
          {preview ? (
            <div className="space-y-3 rounded-lg border border-border bg-surface-2/40 p-3 text-sm">
              <p className="font-medium">Vista previa: todavía no se cambió nada.</p>
              <Summary result={preview} applied={false} />
              <RejectedList items={rejected} fallback={words.singular} />
            </div>
          ) : null}
          {error ? <p className="text-sm text-neg">{error}</p> : null}
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={close} disabled={busy}>
              Cancelar
            </Button>
            {preview ? (
              <Button type="submit" disabled={busy || preview.updated === 0}>
                {busy ? 'Aplicando…' : `Aplicar a ${preview.updated}`}
              </Button>
            ) : (
              <Button type="submit" disabled={busy || nothingChosen}>
                {busy ? 'Revisando…' : 'Ver vista previa'}
              </Button>
            )}
          </div>
        </form>
      )}
    </Modal>
  )
}

function Summary({ result, applied }: { result: BulkResult; applied: boolean }) {
  return (
    <ul className="space-y-1">
      <li>
        <span className="figures font-medium">{result.updated}</span>{' '}
        {applied ? 'corregido' : 'se corregirían'}
        {applied && result.updated !== 1 ? 's' : ''}
      </li>
      {result.unchanged > 0 ? (
        <li className="text-muted">
          <span className="figures">{result.unchanged}</span> ya tenían esos datos
        </li>
      ) : null}
      {result.rejected > 0 ? (
        <li className="text-neg">
          <span className="figures">{result.rejected}</span> no se pueden corregir
        </li>
      ) : null}
    </ul>
  )
}

function RejectedList({ items, fallback }: { items: BulkItem[]; fallback: string }) {
  if (items.length === 0) return null
  return (
    <ul className="max-h-48 divide-y divide-border overflow-y-auto rounded-lg border border-border">
      {items.map((item) => (
        <li key={item.id} className="px-3 py-2 text-xs">
          <p className="font-medium text-ink">
            {item.description ?? fallback.charAt(0).toUpperCase() + fallback.slice(1)}
            {item.date ? <span className="font-normal text-muted"> · {formatDate(item.date)}</span> : null}
            {item.amount ? <span className="figures font-normal text-muted"> · {formatMoney(item.amount)}</span> : null}
          </p>
          <p className="text-neg">{item.detail}</p>
        </li>
      ))}
    </ul>
  )
}
