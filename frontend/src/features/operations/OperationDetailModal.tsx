/** Detalle de un ingreso o gasto: corregirlo y ver su historial.
 *
 *  Pendiente no tiene movimiento ni póliza, así que se corrige directo. De un gasto
 *  pagado o un ingreso cobrado (R3-02, G5) se corrigen fecha, monto, cuenta,
 *  concepto, IVA 16/8 (R3-03, G8), categoría, notas, unidad y contribuyente (punto 2
 *  de La Fe) y, en ingresos, cliente, siempre
 *  con motivo y mientras los meses estén abiertos. Antes de guardar se ven las
 *  pólizas que nacerían: el reverso con la fecha original y la reemisión, o la
 *  reclasificación cuando el dinero no se mueve. Cada cambio queda en el historial
 *  con su valor anterior (HU-09).
 */

import { useEffect, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { HistoryTimeline } from '@/components/ui/HistoryTimeline'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { Money } from '@/components/ui/Money'
import { Segmented } from '@/components/ui/Segmented'
import { StatusBadge } from '@/components/ui/StatusBadge'
import { DimensionSelects, type DimensionValues } from '@/components/ui/DimensionFields'
import { CfdiFields, EMPTY_CFDI, cfdiChanges, cfdiFrom } from '@/features/fiscal/CfdiOperationFields'
import { ProvenanceLine } from '@/features/imports/ProvenanceLine'
import { RevenueExclusion } from '@/features/operations/RevenueExclusion'
import {
  CfdiXmlButton,
  ExpenseCfdiRows,
  ExpenseLinesEditor,
  ExpenseLinesView,
  attachCfdi,
  draftsFrom,
  emptyLine,
  linesPayload,
  linesReady,
  sameLines,
  type LineDraft,
} from '@/features/operations/ExpenseLines'
import { categoryOptions } from '@/lib/categories'
import { formatDate, formatMoney } from '@/lib/format'
import { useDimensions } from '@/lib/hooks'
import { TaxSelect } from '@/components/ui/TaxSelect'
import { TREATMENT_LABELS, defaultTreatment } from '@/lib/taxes'
import type {
  CfdiOperationFields,
  Contact,
  CorrectionPreview,
  CorrectionTaxes,
  ExpenseLine,
  TaxTreatment,
} from '@/types/api'

interface Operation extends CfdiOperationFields {
  id: string
  date: string
  description: string
  amount: string
  category_id: string
  financial_account_id: string | null
  status: string
  notes: string | null
  customer_id?: string | null
  subtotal?: string
  tax_rate?: string
  tax_amount?: string
  tax_treatment?: TaxTreatment
  retention_isr?: string
  retention_iva?: string
  business_unit_id?: string | null
  fiscal_entity_id?: string | null
  /** L4-12, sólo ingresos. */
  exclude_from_revenue?: boolean
  exclude_reason?: string | null
  /** Puntos 3 y 4, sólo gastos: reparto en renglones y factura recibida. */
  lines?: ExpenseLine[]
  cfdi_uuid?: string | null
  cfdi_issuer_rfc?: string | null
  cfdi_series?: string | null
  cfdi_folio?: string | null
}

type Tab = 'detail' | 'history'

function formatRate(rate: string | undefined): string {
  return `${(Number(rate ?? 0) * 100).toLocaleString('es-MX', { maximumFractionDigits: 2 })}%`
}

export function OperationDetailModal({
  operation,
  canWrite,
  endpoint,
  paidLabel,
  accountLabel,
  categories,
  accounts,
  categoryName,
  accountName,
  onClose,
  onSaved,
  customers,
  paidCorrections = false,
}: {
  operation: Operation | null
  /** Captura en adelante: Consulta sólo ve (el API rechaza sus cambios). */
  canWrite: boolean
  endpoint: string
  paidLabel: string
  accountLabel: string
  /** Todas, con su estado: el selector ofrece las activas y la que ya tiene. */
  categories: { id: string; name: string; active?: boolean }[]
  accounts: { id: string; name: string; active: boolean }[]
  categoryName: (id: string) => string
  accountName: (id: string | null) => string
  onClose: () => void
  onSaved: () => void
  /** Sólo ingresos: con los clientes se muestran los datos para la factura. */
  customers?: Contact[]
  /** Lo pagado o cobrado admite corregir categoría, IVA y notas (y cliente) con motivo. */
  paidCorrections?: boolean
}) {
  const [tab, setTab] = useState<Tab>('detail')
  const [error, setError] = useState<string | null>(null)
  const [form, setForm] = useState({
    date: '',
    description: '',
    amount: '',
    category_id: '',
    financial_account_id: '',
    notes: '',
    customer_id: '',
    tax_rate: '0',
    tax_treatment: 'UNCLASSIFIED' as TaxTreatment,
    business_unit_id: '',
    fiscal_entity_id: '',
  })
  const { units, entities } = useDimensions()
  // Punto 3: el reparto que se edita; se compara contra el guardado.
  const [lines, setLines] = useState<LineDraft[]>([])
  const [xmlNotes, setXmlNotes] = useState<string[]>([])
  const [reason, setReason] = useState('')
  const [cfdi, setCfdi] = useState(EMPTY_CFDI)
  // La vista previa vale para el payload con el que se pidió; cualquier cambio la invalida.
  const [preview, setPreview] = useState<{ key: string; data: CorrectionPreview } | null>(null)
  // Abraham (10-dic): impuestos que cambian se confirman a la vista, nunca en silencio.
  const [taxConfirmed, setTaxConfirmed] = useState(false)
  const categoryChoices = categoryOptions(
    categories.filter((category) => category.active !== false || category.id === operation?.category_id),
    (category) => (category.active === false ? `${category.name} (desactivada)` : category.name),
  )

  // Abrir otra operación vuelve a la pestaña de detalle; recargar la misma no.
  useEffect(() => {
    setTab('detail')
    setError(null)
    setReason('')
    setPreview(null)
    setTaxConfirmed(false)
    setXmlNotes([])
  }, [operation?.id])

  useEffect(() => {
    if (!operation) return
    setForm({
      date: operation.date,
      description: operation.description,
      amount: operation.amount,
      category_id: operation.category_id,
      financial_account_id: operation.financial_account_id ?? '',
      notes: operation.notes ?? '',
      customer_id: operation.customer_id ?? '',
      tax_rate: operation.tax_rate ?? '0',
      tax_treatment: operation.tax_treatment ?? defaultTreatment(operation.tax_rate ?? '0'),
      business_unit_id: operation.business_unit_id ?? '',
      fiscal_entity_id: operation.fiscal_entity_id ?? '',
    })
    setCfdi(cfdiFrom(operation))
    setLines(draftsFrom(operation.lines))
  }, [operation])

  /** Los renglones, si cambiaron (`[]` quita el reparto). Valida antes de mandar. */
  function linesChange(): Record<string, unknown> {
    if (!operation || customers) return {}
    if (sameLines(lines, draftsFrom(operation.lines))) return {}
    return { lines: linesPayload(lines) }
  }

  function assertLines() {
    if (lines.length > 0 && !linesReady(form.amount, lines)) {
      throw new Error('Los renglones deben ser al menos dos, cada uno con categoría, y sumar el total al centavo.')
    }
  }

  /** Lo que cambió de lo pagado o cobrado: el historial registra justo eso. */
  function correctionPayload(): Record<string, unknown> {
    if (!operation) return {}
    const payload: Record<string, unknown> = {}
    if (form.date !== operation.date) payload.date = form.date
    if (form.description.trim() !== operation.description) payload.description = form.description.trim()
    if (Number(form.amount) !== Number(operation.amount)) payload.amount = form.amount
    if (form.financial_account_id && form.financial_account_id !== (operation.financial_account_id ?? ''))
      payload.financial_account_id = form.financial_account_id
    const rateChanged = Number(form.tax_rate) !== Number(operation.tax_rate ?? 0)
    if (rateChanged) payload.tax_rate = form.tax_rate
    if (rateChanged || (operation.tax_treatment !== undefined && form.tax_treatment !== operation.tax_treatment))
      payload.tax_treatment = form.tax_treatment
    if (form.category_id !== operation.category_id) payload.category_id = form.category_id
    if (form.notes !== (operation.notes ?? '')) payload.notes = form.notes || null
    if (customers && form.customer_id !== (operation.customer_id ?? '')) payload.customer_id = form.customer_id || null
    Object.assign(payload, dimensionChanges(), linesChange())
    return payload
  }

  /** Unidad y contribuyente que cambiaron; vacío los quita. */
  function dimensionChanges(): Record<string, string | null> {
    if (!operation) return {}
    const changes: Record<string, string | null> = {}
    if (form.business_unit_id !== (operation.business_unit_id ?? ''))
      changes.business_unit_id = form.business_unit_id || null
    if (form.fiscal_entity_id !== (operation.fiscal_entity_id ?? ''))
      changes.fiscal_entity_id = form.fiscal_entity_id || null
    return changes
  }

  const saveMutation = useMutation({
    mutationFn: async (target: 'edit' | 'correction' | 'cfdi') => {
      if (!operation) return
      const treatmentChanged = operation.tax_treatment !== undefined && form.tax_treatment !== operation.tax_treatment
      if (target === 'correction') {
        // Lo pagado o cobrado: primero la vista previa de las pólizas, luego se confirma.
        assertLines()
        const payload = correctionPayload()
        if (Object.keys(payload).length === 0) return
        const key = JSON.stringify(payload)
        if (preview?.key !== key) {
          const response = await api.post<CorrectionPreview>(`${endpoint}/${operation.id}/correction-preview`, payload)
          setPreview({ key, data: response.data })
          setTaxConfirmed(false)
          return 'previewed'
        }
        const review = preview.data.tax_review
        await api.patch(`${endpoint}/${operation.id}`, {
          ...payload,
          reason: reason.trim(),
          ...(review?.retention_review_required && taxConfirmed ? { recalculate_retentions: true } : {}),
          ...(review?.prior_month && taxConfirmed ? { confirm_prior_month_tax: true } : {}),
        })
        setReason('')
        setPreview(null)
        setTaxConfirmed(false)
        return
      }
      // Sólo lo que cambió: el historial registra exactamente lo que se tocó.
      const payload: Record<string, unknown> = customers ? cfdiChanges(cfdi, operation) : {}
      if (target === 'cfdi' || operation.status !== 'PENDING') {
        // Los datos para la factura no tocan el libro: se corrigen en cualquier estado.
        if (Object.keys(payload).length > 0) await api.patch(`${endpoint}/${operation.id}`, payload)
        return
      }
      if (form.date !== operation.date) payload.date = form.date
      if (form.description.trim() !== operation.description) payload.description = form.description.trim()
      if (Number(form.amount) !== Number(operation.amount)) payload.amount = form.amount
      if (Number(form.tax_rate) !== Number(operation.tax_rate ?? 0)) payload.tax_rate = form.tax_rate
      if (treatmentChanged) payload.tax_treatment = form.tax_treatment
      if (form.category_id !== operation.category_id) payload.category_id = form.category_id
      if (form.financial_account_id !== (operation.financial_account_id ?? ''))
        payload.financial_account_id = form.financial_account_id || null
      if (form.notes !== (operation.notes ?? '')) payload.notes = form.notes || null
      assertLines()
      Object.assign(payload, dimensionChanges(), linesChange())
      if (Object.keys(payload).length === 0) return
      await api.patch(`${endpoint}/${operation.id}`, payload)
    },
    onSuccess: (outcome) => {
      setError(null)
      if (outcome === 'previewed') return
      onSaved()
      setTab('history')
    },
    onError: (err) => setError(errorMessage(err)),
  })

  if (!operation) return null
  const editable = operation.status === 'PENDING' && canWrite
  const correctable = operation.status === 'PAID' && paidCorrections && canWrite
  const customer = customers?.find((item) => item.id === operation.customer_id)
  const correctionKey = correctable ? JSON.stringify(correctionPayload()) : '{}'
  const pendingChanges = correctionKey !== '{}'
  const previewFresh = preview !== null && preview.key === correctionKey
  const noun = customers ? 'ingreso' : 'gasto'
  const dimensions: DimensionValues = {
    business_unit_id: form.business_unit_id,
    fiscal_entity_id: form.fiscal_entity_id,
  }
  const currentDimensions: DimensionValues = {
    business_unit_id: operation.business_unit_id ?? '',
    fiscal_entity_id: operation.fiscal_entity_id ?? '',
  }
  const unitName = units.find((unit) => unit.id === operation.business_unit_id)?.name
  const entityName = entities.find((entity) => entity.id === operation.fiscal_entity_id)?.name
  const paidWord = customers ? 'cobro' : 'pago'
  /** Cualquier cambio del formulario de corrección invalida la vista previa. */
  function setCorrection(next: typeof form) {
    setForm(next)
    setPreview(null)
  }
  const isExpense = !customers
  const split = lines.length > 0
  /** «Repartir en renglones» (punto 3), en pendiente y en Corregir. */
  function linesEditor(onChange: (next: LineDraft[]) => void) {
    if (!isExpense) return null
    return split ? (
      <div className="space-y-2">
        <ExpenseLinesEditor
          lines={lines}
          onChange={onChange}
          total={form.amount}
          taxRate={form.tax_rate}
          categoryChoices={categoryChoices}
        />
        <Button variant="ghost" onClick={() => onChange([])}>
          No repartir: una sola categoría y unidad
        </Button>
      </div>
    ) : (
      <Button
        variant="secondary"
        onClick={() =>
          onChange([
            {
              ...emptyLine(form.category_id),
              amount: form.amount,
              business_unit_id: form.business_unit_id,
            },
            emptyLine(form.category_id),
          ])
        }
      >
        Repartir en renglones
      </Button>
    )
  }
  function setCorrectionLines(next: LineDraft[]) {
    setLines(next)
    setPreview(null)
  }
  const categoryField = (onChange: (value: string) => void) =>
    isExpense && split ? null : (
      <SelectInput
        label="Categoría"
        required
        options={categoryChoices}
        value={form.category_id}
        onChange={(event) => onChange(event.target.value)}
      />
    )

  return (
    <Modal title={operation.description} open onClose={onClose}>
      <div className="mb-4 flex items-center justify-between gap-3">
        <Segmented<Tab>
          size="sm"
          options={[
            { key: 'detail', label: 'Detalle' },
            { key: 'history', label: 'Historial' },
          ]}
          value={tab}
          onChange={setTab}
        />
        <StatusBadge status={operation.status} paidLabel={paidLabel} />
      </div>
      {tab === 'detail' ? (
        <ProvenanceLine
          sourceType={endpoint === '/income' ? 'income' : 'expense'}
          sourceId={operation.id}
          className="-mt-2 mb-4"
        />
      ) : null}

      {tab === 'history' ? (
        <div className="max-h-[60vh] overflow-y-auto pr-1">
          <HistoryTimeline endpoint={endpoint} entityId={operation.id} />
        </div>
      ) : editable ? (
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault()
            saveMutation.mutate('edit')
          }}
        >
          <TextInput
            label="Concepto"
            required
            value={form.description}
            onChange={(event) => setForm({ ...form, description: event.target.value })}
          />
          <div className="grid grid-cols-2 gap-3">
            <TextInput
              label="Monto total"
              required
              inputMode="decimal"
              value={form.amount}
              onChange={(event) => setForm({ ...form, amount: event.target.value })}
            />
            <TextInput
              label="Fecha"
              type="date"
              required
              value={form.date}
              onChange={(event) => setForm({ ...form, date: event.target.value })}
            />
          </div>
          {operation.tax_rate !== undefined ? (
            <TaxSelect
              total={form.amount}
              rate={form.tax_rate}
              treatment={form.tax_treatment}
              onRateChange={(rate) => setForm({ ...form, tax_rate: rate })}
              onTaxChange={(rate, treatment) => setForm({ ...form, tax_rate: rate, tax_treatment: treatment })}
            />
          ) : null}
          {categoryField((value) => setForm({ ...form, category_id: value }))}
          {linesEditor(setLines)}
          <SelectInput
            label={`${accountLabel} (opcional)`}
            placeholder="Todavía no lo sé"
            options={accounts
              .filter((account) => account.active || account.id === form.financial_account_id)
              .map((account) => ({ value: account.id, label: account.name }))}
            value={form.financial_account_id}
            onChange={(event) => setForm({ ...form, financial_account_id: event.target.value })}
          />
          <DimensionSelects
            value={dimensions}
            current={currentDimensions}
            onChange={(next) => setForm({ ...form, ...next })}
          />
          <TextInput
            label="Notas (opcional)"
            value={form.notes}
            onChange={(event) => setForm({ ...form, notes: event.target.value })}
          />
          {customers ? (
            <CfdiFields
              title="Datos para la factura (opcional)"
              value={cfdi}
              onChange={setCfdi}
              customer={customer}
            />
          ) : null}
          <p className="text-xs text-muted">
            Cada cambio queda en el historial con su valor anterior.
          </p>
          {error ? <p className="text-sm text-neg">{error}</p> : null}
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={onClose}>
              Cerrar
            </Button>
            <Button type="submit" disabled={saveMutation.isPending}>
              {saveMutation.isPending ? 'Guardando…' : 'Guardar cambios'}
            </Button>
          </div>
        </form>
      ) : (
        <div className="space-y-3 text-sm">
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2">
            <dt className="text-muted">Monto</dt>
            <dd>
              <Money value={operation.amount} tone="ink" />
            </dd>
            {operation.tax_rate !== undefined ? (
              <>
                <dt className="text-muted">Desglose</dt>
                <dd className="figures">
                  Base {formatMoney(operation.subtotal ?? operation.amount)}
                  {Number(operation.tax_amount ?? 0) > 0
                    ? ` · IVA ${formatRate(operation.tax_rate)} ${formatMoney(operation.tax_amount ?? 0)}`
                    : ''}
                </dd>
                <dt className="text-muted">IVA</dt>
                <dd>
                  {operation.tax_treatment ? TREATMENT_LABELS[operation.tax_treatment] : '—'}
                  {operation.tax_treatment === 'UNCLASSIFIED' ? (
                    <span className="ml-1 text-xs text-warn">pendiente de revisar</span>
                  ) : null}
                </dd>
              </>
            ) : null}
            {Number(operation.retention_isr ?? 0) + Number(operation.retention_iva ?? 0) > 0 ? (
              <>
                <dt className="text-muted">Retenciones</dt>
                <dd className="figures">
                  ISR {formatMoney(operation.retention_isr ?? 0)} · IVA {formatMoney(operation.retention_iva ?? 0)}
                </dd>
              </>
            ) : null}
            <dt className="text-muted">Fecha</dt>
            <dd>{formatDate(operation.date)}</dd>
            <dt className="text-muted">Categoría</dt>
            <dd>{categoryName(operation.category_id)}</dd>
            <dt className="text-muted">Cuenta</dt>
            <dd>{accountName(operation.financial_account_id)}</dd>
            {unitName ? (
              <>
                <dt className="text-muted">Unidad</dt>
                <dd>{unitName}</dd>
              </>
            ) : null}
            {entityName ? (
              <>
                <dt className="text-muted">Contribuyente</dt>
                <dd>{entityName}</dd>
              </>
            ) : null}
            {operation.notes ? (
              <>
                <dt className="text-muted">Notas</dt>
                <dd>{operation.notes}</dd>
              </>
            ) : null}
          </dl>
          {isExpense && operation.lines?.length ? (
            <ExpenseLinesView lines={operation.lines} categoryName={categoryName} />
          ) : null}
          <p className="text-xs text-muted">
            {!canWrite
              ? 'Tu permiso es de consulta: puedes verla, no modificarla.'
              : operation.status === 'CANCELLED'
                ? 'Está cancelada: ya no se puede modificar.'
                : correctable
                  ? `Ya movió dinero. Abajo la corriges: nada se borra, el ${paidWord} original queda revertido en su fecha y el corregido se registra con folio del mes que corresponde.`
                  : 'Ya movió dinero: para corregirla, cancélala con el botón Cancelar de la lista (se registra un reverso que deshace el movimiento de dinero) y regístrala de nuevo. Así la contabilidad conserva el rastro.'}
          </p>
          {correctable ? (
            <form
              className="space-y-3 border-t border-border pt-4"
              onSubmit={(event) => {
                event.preventDefault()
                saveMutation.mutate('correction')
              }}
            >
              <div>
                <h3 className="text-sm font-semibold">Corregir</h3>
                <p className="text-xs text-muted">
                  Fecha, monto, cuenta, concepto, unidad o contribuyente: se revierte el {paidWord} con su fecha
                  original y se registra el corregido. Categoría o IVA solos: una póliza de reclasificación, sin mover dinero. Los meses
                  involucrados deben estar abiertos.
                </p>
              </div>
              <TextInput
                label="Concepto"
                required
                maxLength={500}
                value={form.description}
                onChange={(event) => setCorrection({ ...form, description: event.target.value })}
              />
              <div className="grid grid-cols-2 gap-3">
                <TextInput
                  label="Monto total"
                  required
                  inputMode="decimal"
                  value={form.amount}
                  onChange={(event) => setCorrection({ ...form, amount: event.target.value })}
                />
                <TextInput
                  label={`Fecha del ${paidWord}`}
                  type="date"
                  required
                  value={form.date}
                  onChange={(event) => setCorrection({ ...form, date: event.target.value })}
                />
              </div>
              <SelectInput
                label={accountLabel}
                required
                options={accounts
                  .filter((account) => account.active || account.id === form.financial_account_id)
                  .map((account) => ({ value: account.id, label: account.name }))}
                value={form.financial_account_id}
                onChange={(event) => setCorrection({ ...form, financial_account_id: event.target.value })}
              />
              {operation.tax_rate !== undefined ? (
                <TaxSelect
                  total={form.amount}
                  rate={form.tax_rate}
                  treatment={form.tax_treatment}
                  onRateChange={(rate) => setCorrection({ ...form, tax_rate: rate })}
                  onTaxChange={(rate, treatment) => setCorrection({ ...form, tax_rate: rate, tax_treatment: treatment })}
                />
              ) : null}
              {categoryField((value) => setCorrection({ ...form, category_id: value }))}
              {linesEditor(setCorrectionLines)}
              <DimensionSelects
                value={dimensions}
                current={currentDimensions}
                onChange={(next) => setCorrection({ ...form, ...next })}
              />
              {customers ? (
                <SelectInput
                  label="Cliente (opcional)"
                  placeholder="Sin cliente"
                  options={customers.map((item) => ({ value: item.id, label: item.name }))}
                  value={form.customer_id}
                  onChange={(event) => setCorrection({ ...form, customer_id: event.target.value })}
                />
              ) : null}
              <TextInput
                label="Notas (opcional)"
                value={form.notes}
                onChange={(event) => setCorrection({ ...form, notes: event.target.value })}
              />
              <TextInput
                label="Motivo de la corrección"
                hint="Queda en el historial con el valor anterior."
                required
                minLength={3}
                maxLength={500}
                value={reason}
                onChange={(event) => setReason(event.target.value)}
              />
              {previewFresh && preview ? <PreviewPanel preview={preview.data} noun={noun} /> : null}
              {previewFresh && preview?.data.tax_review ? (
                <label className="flex cursor-pointer items-start gap-2 rounded-lg border border-warn/40 bg-warn/10 p-3 text-sm">
                  <input
                    type="checkbox"
                    checked={taxConfirmed}
                    onChange={(event) => setTaxConfirmed(event.target.checked)}
                    className="mt-0.5 h-4 w-4 accent-[hsl(var(--accent))]"
                  />
                  <span>
                    {preview.data.tax_review.message}{' '}
                    <span className="font-medium">
                      {preview.data.tax_review.retention_review_required
                        ? 'Revisé la base y las retenciones nuevas'
                        : 'Lo revisé'}
                      {preview.data.tax_review.prior_month ? ' y lo confirmé con la contadora' : ''}.
                    </span>
                  </span>
                </label>
              ) : null}
              {error ? <p className="text-sm text-neg">{error}</p> : null}
              <div className="flex justify-end gap-2">
                {previewFresh ? (
                  <Button variant="ghost" onClick={() => setPreview(null)} disabled={saveMutation.isPending}>
                    Seguir editando
                  </Button>
                ) : null}
                <Button
                  type="submit"
                  disabled={
                    saveMutation.isPending ||
                    !pendingChanges ||
                    (previewFresh && preview?.data.needs_authorization) ||
                    (previewFresh && !!preview?.data.tax_review && !taxConfirmed)
                  }
                >
                  {saveMutation.isPending
                    ? previewFresh
                      ? 'Guardando…'
                      : 'Revisando…'
                    : previewFresh
                      ? 'Confirmar corrección'
                      : 'Ver cómo queda'}
                </Button>
              </div>
            </form>
          ) : null}
          {customers && canWrite ? (
            <form
              className="space-y-3 border-t border-border pt-4"
              onSubmit={(event) => {
                event.preventDefault()
                saveMutation.mutate('cfdi')
              }}
            >
              <div>
                <h3 className="text-sm font-semibold">Datos para la factura</h3>
                <p className="text-xs text-muted">Se pueden corregir siempre: no cambian tus números.</p>
              </div>
              <CfdiFields collapsible={false} value={cfdi} onChange={setCfdi} customer={customer} />
              {error ? <p className="text-sm text-neg">{error}</p> : null}
              <div className="flex justify-end">
                <Button type="submit" disabled={saveMutation.isPending}>
                  {saveMutation.isPending ? 'Guardando…' : 'Guardar datos de factura'}
                </Button>
              </div>
            </form>
          ) : null}
        </div>
      )}
      {tab === 'detail' && isExpense ? (
        <div className="mt-4 space-y-2 border-t border-border pt-4 text-sm">
          {operation.cfdi_uuid ? (
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2">
              <ExpenseCfdiRows expense={operation} />
            </dl>
          ) : canWrite && operation.status !== 'CANCELLED' ? (
            <div className="flex flex-wrap items-center gap-2">
              <CfdiXmlButton
                label="Ligar XML de la factura"
                onError={setError}
                onRead={async (_proposal, file) => {
                  try {
                    setXmlNotes(await attachCfdi(operation.id, file))
                    setError(null)
                    onSaved()
                  } catch (err) {
                    setError(errorMessage(err))
                  }
                }}
              />
              <span className="text-xs text-muted">Guarda el XML como adjunto con su UUID, folio y RFC.</span>
            </div>
          ) : (
            <p className="text-xs text-muted">Sin factura ligada.</p>
          )}
          {error && !editable && !correctable ? <p className="text-sm text-neg">{error}</p> : null}
          {xmlNotes.length > 0 ? (
            <ul className="space-y-1 rounded-lg border border-warn/40 bg-warn/10 p-2 text-xs">
              {xmlNotes.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
      {tab === 'detail' && customers ? (
        <RevenueExclusion
          incomeId={operation.id}
          status={operation.status}
          excluded={Boolean(operation.exclude_from_revenue)}
          reason={operation.exclude_reason}
          onSaved={onSaved}
        />
      ) : null}
    </Modal>
  )
}

const ROLE_LABELS: Record<CorrectionPreview['entries'][number]['role'], string> = {
  REVERSAL: 'Reverso',
  REISSUE: 'Corregida',
  RECLASSIFICATION: 'Reclasificación',
}

/** Vista previa de la corrección: pólizas y movimientos que nacerían. */
export function PreviewPanel({ preview, noun }: { preview: CorrectionPreview; noun: string }) {
  const { operation } = preview
  return (
    <div className="space-y-3 rounded-lg border border-border bg-surface-2/40 p-3 text-sm">
      <p className="font-medium">Así quedaría. Todavía no se guardó nada.</p>
      <p className="figures text-xs text-muted">
        {formatDate(operation.date)} · Total {formatMoney(operation.amount)} · Base {formatMoney(operation.subtotal)}
        {Number(operation.tax_amount) > 0
          ? ` · IVA ${formatRate(operation.tax_rate)} ${formatMoney(operation.tax_amount)}`
          : ' · Sin IVA'}
      </p>
      {preview.taxes ? <TaxesPanel taxes={preview.taxes} /> : null}
      {preview.needs_authorization ? (
        <p className="text-xs text-neg">
          Este monto llega al umbral de autorización: pide a quien autoriza que haga la corrección.
        </p>
      ) : null}
      {preview.entries.length === 0 ? (
        <p className="text-xs text-muted">No se registra ninguna póliza: sólo cambia el historial del {noun}.</p>
      ) : (
        <ul className="space-y-2">
          {preview.entries.map((entry) => (
            <li key={entry.folio} className="rounded border border-border bg-surface px-3 py-2">
              <p className="text-xs">
                <span className="font-medium text-ink">{ROLE_LABELS[entry.role]}</span>
                <span className="text-muted">
                  {' '}
                  · <span className="figures">{entry.folio}</span> · {formatDate(entry.date)}
                </span>
              </p>
              <table className="mt-1 w-full text-xs">
                <tbody>
                  {entry.lines.map((line, index) => (
                    <tr key={index}>
                      <td className="py-0.5 text-muted">
                        <span className="figures">{line.account_code}</span> {line.account_name}
                      </td>
                      <td className="figures py-0.5 text-right">
                        {Number(line.debit) > 0 ? formatMoney(line.debit) : ''}
                      </td>
                      <td className="figures py-0.5 text-right">
                        {Number(line.credit) > 0 ? formatMoney(line.credit) : ''}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </li>
          ))}
        </ul>
      )}
      {preview.movements.length > 0 ? (
        <ul className="space-y-0.5 text-xs text-muted">
          {preview.movements.map((movement, index) => (
            <li key={index}>
              {movement.transaction_type.startsWith('REVERSAL') ? 'Revierte' : 'Registra'}{' '}
              <span className="figures text-ink">{formatMoney(movement.amount)}</span> en{' '}
              {movement.account_name ?? 'la cuenta'} el {formatDate(movement.date)}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-xs text-muted">El dinero no se mueve: los saldos quedan igual.</p>
      )}
      <p className="text-xs text-muted">Los folios son provisionales: se asignan al confirmar.</p>
    </div>
  )
}

/** Abraham (10-dic): lo fiscal antes → después, para revisarlo antes de guardar. */
function TaxesPanel({ taxes }: { taxes: CorrectionTaxes }) {
  const rate = (value: string | null) => (value === null ? 'importe fijo' : formatRate(value))
  const rows: { label: string; before: string; after: string }[] = [
    { label: 'Base', before: formatMoney(taxes.base.before), after: formatMoney(taxes.base.after) },
    {
      label: 'IVA',
      before: `${formatRate(taxes.tax_rate.before)} · ${formatMoney(taxes.tax_amount.before)}`,
      after: `${formatRate(taxes.tax_rate.after)} · ${formatMoney(taxes.tax_amount.after)}`,
    },
    ...taxes.retentions.map((item) => ({
      label: `Retención ${item.kind}`,
      before: `${rate(item.before.rate)} sobre ${formatMoney(item.before.base)} · ${formatMoney(item.before.amount)}`,
      after: `${rate(item.after.rate)} sobre ${formatMoney(item.after.base)} · ${formatMoney(item.after.amount)}`,
    })),
  ]
  return (
    <div className="rounded border border-border bg-surface px-3 py-2">
      <p className="text-xs font-medium text-ink">Impuestos</p>
      <table className="mt-1 w-full text-xs">
        <thead>
          <tr className="text-muted">
            <th className="py-0.5 text-left font-normal" />
            <th className="py-0.5 text-right font-normal">Antes</th>
            <th className="py-0.5 text-right font-normal">Después</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.label} className={row.before !== row.after ? 'text-ink' : 'text-muted'}>
              <td className="py-0.5">{row.label}</td>
              <td className="figures py-0.5 text-right">{row.before}</td>
              <td className="figures py-0.5 text-right">{row.after}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
