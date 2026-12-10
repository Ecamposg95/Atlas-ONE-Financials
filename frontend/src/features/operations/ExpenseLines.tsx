/**
 * Puntos 3 y 4 de La Fe, en el gasto:
 * - «Repartir en renglones»: el gasto entre categorías, unidades o proyectos.
 *   Cada renglón lleva su monto (con IVA); su base y su IVA salen de la tasa
 *   del gasto. La suma debe ser el total al centavo.
 * - «Cargar XML»: lee la factura recibida y propone el gasto.
 * - Datos de la factura (UUID, serie y folio, RFC) en el detalle.
 */
import { useRef, useState } from 'react'
import { FileCode2, Plus, X } from 'lucide-react'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { formatMoney } from '@/lib/format'
import { useDimensions } from '@/lib/hooks'
import type { ExpenseCfdiProposal, ExpenseLine } from '@/types/api'

export interface LineDraft {
  description: string
  amount: string
  category_id: string
  business_unit_id: string
  project_id: string
}

export const emptyLine = (category_id = ''): LineDraft => ({
  description: '',
  amount: '',
  category_id,
  business_unit_id: '',
  project_id: '',
})

export function draftsFrom(lines: ExpenseLine[] | undefined): LineDraft[] {
  return (lines ?? []).map((line) => ({
    description: line.description ?? '',
    amount: String(Number(line.amount).toFixed(2)),
    category_id: line.category_id,
    business_unit_id: line.business_unit_id ?? '',
    project_id: line.project_id ?? '',
  }))
}

/** El cuerpo `lines` del API. */
export function linesPayload(lines: LineDraft[]) {
  return lines.map((line) => ({
    description: line.description.trim() || null,
    amount: line.amount,
    category_id: line.category_id,
    business_unit_id: line.business_unit_id || null,
    project_id: line.project_id || null,
  }))
}

const cents = (value: string | number) => Math.round(Number(value || 0) * 100)

/** Centavos por repartir (negativo: sobran). */
export function remainingCents(total: string, lines: LineDraft[]): number {
  return cents(total) - lines.reduce((sum, line) => sum + cents(line.amount), 0)
}

export function linesReady(total: string, lines: LineDraft[]): boolean {
  return (
    lines.length >= 2 &&
    remainingCents(total, lines) === 0 &&
    lines.every((line) => line.category_id && cents(line.amount) > 0)
  )
}

export function sameLines(a: LineDraft[], b: LineDraft[]): boolean {
  return JSON.stringify(linesPayload(a)) === JSON.stringify(linesPayload(b))
}

export function ExpenseLinesEditor({
  lines,
  onChange,
  total,
  taxRate,
  categoryChoices,
  projects,
}: {
  lines: LineDraft[]
  onChange: (next: LineDraft[]) => void
  total: string
  taxRate: string
  categoryChoices: { value: string; label: string }[]
  projects?: { id: string; name: string }[]
}) {
  const { units, hasUnits } = useDimensions()
  const remaining = remainingCents(total, lines)
  const rate = Number(taxRate || 0)
  const update = (index: number, patch: Partial<LineDraft>) =>
    onChange(lines.map((line, at) => (at === index ? { ...line, ...patch } : line)))
  return (
    <div className="space-y-3 rounded-lg border border-border bg-surface-2/40 p-3">
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm font-medium">Renglones</p>
        <p
          className={`figures text-xs ${remaining === 0 ? 'text-pos' : 'text-warn'}`}
          aria-live="polite"
        >
          {remaining === 0
            ? 'Cuadra con el total'
            : remaining > 0
              ? `Falta repartir ${formatMoney(remaining / 100)}`
              : `Sobran ${formatMoney(-remaining / 100)}`}
        </p>
      </div>
      {lines.map((line, index) => {
        const vat = rate > 0 ? Number(line.amount || 0) - Number(line.amount || 0) / (1 + rate) : 0
        return (
          <div key={index} className="space-y-2 border-t border-border pt-3 first:border-t-0 first:pt-0">
            <div className="grid grid-cols-[1fr_8rem_auto] items-end gap-2">
              <TextInput
                label={`Renglón ${index + 1}`}
                placeholder="Concepto (opcional)"
                maxLength={500}
                value={line.description}
                onChange={(event) => update(index, { description: event.target.value })}
              />
              <TextInput
                label="Monto"
                type="number"
                min="0.01"
                step="0.01"
                required
                placeholder="0.00"
                value={line.amount}
                onChange={(event) => update(index, { amount: event.target.value })}
              />
              <Button
                variant="ghost"
                aria-label={`Quitar renglón ${index + 1}`}
                onClick={() => onChange(lines.filter((_, at) => at !== index))}
              >
                <X className="h-4 w-4" />
              </Button>
            </div>
            <div className={`grid gap-2 ${hasUnits ? 'sm:grid-cols-2' : ''}`}>
              <SelectInput
                label="Categoría"
                required
                placeholder="Elige una"
                options={categoryChoices}
                value={line.category_id}
                onChange={(event) => update(index, { category_id: event.target.value })}
              />
              {hasUnits ? (
                <SelectInput
                  label="Unidad"
                  placeholder="Sin unidad"
                  options={units
                    .filter((unit) => unit.active || unit.id === line.business_unit_id)
                    .map((unit) => ({ value: unit.id, label: unit.name }))}
                  value={line.business_unit_id}
                  onChange={(event) => update(index, { business_unit_id: event.target.value })}
                />
              ) : null}
            </div>
            {(projects ?? []).length > 0 ? (
              <SelectInput
                label="Proyecto (opcional)"
                placeholder="Sin proyecto"
                options={(projects ?? []).map((project) => ({ value: project.id, label: project.name }))}
                value={line.project_id}
                onChange={(event) => update(index, { project_id: event.target.value })}
              />
            ) : null}
            {rate > 0 && Number(line.amount) > 0 ? (
              <p className="figures text-xs text-muted">
                Base {formatMoney(Number(line.amount) - vat)} · IVA {formatMoney(vat)}
              </p>
            ) : null}
          </div>
        )
      })}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Button
          variant="secondary"
          onClick={() =>
            onChange([
              ...lines,
              { ...emptyLine(lines[0]?.category_id), amount: remaining > 0 ? (remaining / 100).toFixed(2) : '' },
            ])
          }
        >
          <Plus className="h-4 w-4" /> Agregar renglón
        </Button>
        <p className="text-xs text-muted">Cada renglón comparte la tasa de IVA del gasto.</p>
      </div>
    </div>
  )
}

/** El reparto en el detalle (sólo lectura). */
export function ExpenseLinesView({
  lines,
  categoryName,
}: {
  lines: ExpenseLine[]
  categoryName: (id: string) => string
}) {
  const { units } = useDimensions()
  if (lines.length === 0) return null
  return (
    <div className="panel p-3">
      <p className="mb-2 text-sm font-medium">Repartido en {lines.length} renglones</p>
      <ul className="space-y-1 text-sm">
        {lines.map((line) => (
          <li key={line.id} className="flex items-baseline justify-between gap-3">
            <span className="min-w-0 truncate">
              {line.description || categoryName(line.category_id)}
              <span className="text-muted">
                {' · '}
                {categoryName(line.category_id)}
                {line.business_unit_id
                  ? ` · ${units.find((unit) => unit.id === line.business_unit_id)?.name ?? 'Unidad'}`
                  : ''}
              </span>
            </span>
            <span className="figures shrink-0">{formatMoney(line.amount)}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

interface CfdiData {
  cfdi_uuid?: string | null
  cfdi_issuer_rfc?: string | null
  cfdi_series?: string | null
  cfdi_folio?: string | null
}

/** UUID, serie y folio y RFC de la factura recibida (punto 4). */
export function ExpenseCfdiRows({ expense }: { expense: CfdiData }) {
  if (!expense.cfdi_uuid) return null
  const folio = [expense.cfdi_series, expense.cfdi_folio].filter(Boolean).join('-')
  return (
    <>
      <dt className="text-muted">Factura</dt>
      <dd>
        {folio ? <span className="figures">{folio}</span> : null}
        {expense.cfdi_issuer_rfc ? (
          <span className="text-muted">
            {folio ? ' · ' : ''}RFC {expense.cfdi_issuer_rfc}
          </span>
        ) : null}
      </dd>
      <dt className="text-muted">UUID</dt>
      <dd className="figures break-all text-xs">{expense.cfdi_uuid}</dd>
    </>
  )
}

/** Lee el XML de la factura y devuelve la propuesta del gasto. */
export async function readCfdiProposal(file: File): Promise<ExpenseCfdiProposal> {
  const body = new FormData()
  body.append('file', file)
  const response = await api.post<ExpenseCfdiProposal>('/expenses/cfdi-proposal', body)
  return response.data
}

/** Liga el XML al gasto: queda como adjunto y con sus datos. Devuelve avisos. */
export async function attachCfdi(expenseId: string, file: File): Promise<string[]> {
  const body = new FormData()
  body.append('file', file)
  const response = await api.post<{ warnings: string[] }>(`/expenses/${expenseId}/cfdi`, body)
  return response.data.warnings
}

/** Botón «Cargar XML»: lee la factura y entrega la propuesta y el archivo. */
export function CfdiXmlButton({
  label = 'Cargar XML',
  onRead,
  onError,
}: {
  label?: string
  onRead: (proposal: ExpenseCfdiProposal, file: File) => void
  onError: (message: string) => void
}) {
  const input = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState(false)
  return (
    <>
      <input
        ref={input}
        type="file"
        accept=".xml,application/xml,text/xml"
        className="hidden"
        onChange={async (event) => {
          const file = event.target.files?.[0]
          event.target.value = ''
          if (!file) return
          setBusy(true)
          try {
            onRead(await readCfdiProposal(file), file)
          } catch (err) {
            onError(errorMessage(err))
          } finally {
            setBusy(false)
          }
        }}
      />
      <Button variant="secondary" disabled={busy} onClick={() => input.current?.click()}>
        <FileCode2 className="h-4 w-4" /> {busy ? 'Leyendo…' : label}
      </Button>
    </>
  )
}
