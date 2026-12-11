import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { formatDate, formatMoney, today } from '@/lib/format'
import type { FinancialAccount, LinkedSettlementPreview, SettlementCandidate, SettlementCandidates } from '@/types/api'
import { FEE_TAX_OPTIONS, feeTaxOption } from './SettlementsModal'

const KIND_LABEL: Record<SettlementCandidate['kind'], string> = {
  PROCESSOR_TRANSFER: 'Traspaso del procesador',
  INCOME: 'Venta en el banco',
  OTHER: 'Otro',
}

function shiftDays(iso: string, days: number): string {
  const date = new Date(`${iso}T12:00:00`)
  date.setDate(date.getDate() + days)
  return date.toISOString().slice(0, 10)
}

/** Fecha y monto del movimiento con su clase, para elegir el que es el depósito. */
export function CandidateTable({
  items,
  selected,
  onSelect,
}: {
  items: SettlementCandidate[]
  selected?: string
  onSelect?: (item: SettlementCandidate) => void
}) {
  if (items.length === 0) {
    return <p className="text-sm text-muted">No hay entradas en el banco en esas fechas.</p>
  }
  return (
    <div className="panel overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-[11px] font-semibold tracking-wide text-muted">
            <th className="px-3 py-2">Fecha</th>
            <th className="px-3 py-2">Movimiento</th>
            <th className="px-3 py-2">Qué es</th>
            <th className="px-3 py-2 text-right">Monto</th>
            {onSelect ? <th className="px-3 py-2" /> : null}
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {items.map((item) => (
            <tr key={item.transaction_id} className={selected === item.transaction_id ? 'bg-surface-2' : ''}>
              <td className="whitespace-nowrap px-3 py-2">{formatDate(item.date)}</td>
              <td className="px-3 py-2">
                <div className="max-w-[16rem] truncate">{item.description}</div>
                {item.reference ? <div className="text-xs text-muted">{item.reference}</div> : null}
              </td>
              <td className="px-3 py-2 text-xs text-muted">
                {item.linked_settlement_id
                  ? 'Ya ligado a una liquidación'
                  : item.kind === 'OTHER'
                    ? (item.note ?? 'No se liga')
                    : KIND_LABEL[item.kind]}
                {item.reconciled ? ' · conciliado' : ''}
              </td>
              <td className="figures px-3 py-2 text-right">{formatMoney(item.amount)}</td>
              {onSelect ? (
                <td className="px-3 py-2 text-right">
                  {item.linkable ? (
                    <Button variant="ghost" className="px-2! py-1! text-xs" onClick={() => onSelect(item)}>
                      {selected === item.transaction_id ? 'Elegido' : 'Elegir'}
                    </Button>
                  ) : null}
                </td>
              ) : null}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** Vista previa: pólizas que se crean o revierten y saldos resultantes. */
export function LinkPreviewPanel({ preview }: { preview: LinkedSettlementPreview }) {
  return (
    <div className="panel space-y-3 p-3 text-sm">
      <p>{preview.explanation}</p>
      {preview.cancels.map((cancel) => (
        <p key={cancel.id} className="text-neg">
          Se cancela la venta «{cancel.description}» del {formatDate(cancel.date)} por{' '}
          <span className="figures">{formatMoney(cancel.amount)}</span>.
        </p>
      ))}
      {preview.entries.map((entry, index) => (
        <div key={index}>
          <div className="text-[11px] font-semibold tracking-wide text-muted">
            {entry.action === 'REVERSE' ? 'Se revierte · ' : 'Se crea · '}
            {entry.title}
          </div>
          <table className="mt-1 w-full text-xs">
            <tbody>
              {entry.lines.map((line, lineIndex) => (
                <tr key={lineIndex}>
                  <td className="py-0.5 pr-2 text-muted">{line.code}</td>
                  <td className="py-0.5">{line.name}</td>
                  <td className="figures py-0.5 text-right">{Number(line.debit) ? formatMoney(line.debit) : ''}</td>
                  <td className="figures py-0.5 text-right">{Number(line.credit) ? formatMoney(line.credit) : ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
      <div className="grid grid-cols-2 gap-2 text-xs text-muted">
        <div>
          {preview.processor_name}: <span className="figures">{formatMoney(preview.processor_balance_before)}</span> →{' '}
          <span className="figures text-ink">{formatMoney(preview.processor_balance_after)}</span>
        </div>
        <div>
          {preview.bank_name}: <span className="figures">{formatMoney(preview.bank_balance_before)}</span> →{' '}
          <span className="figures text-ink">{formatMoney(preview.bank_balance_after)}</span> (no cambia)
        </div>
      </div>
      {!preview.enough ? (
        <p className="text-neg">{preview.processor_name} no tiene saldo suficiente para esta liquidación.</p>
      ) : null}
    </div>
  )
}

/** NP4 · «El depósito ya está registrado en el banco»: liquidar contra ese
 *  movimiento en vez de crear otro depósito. */
export function LinkedSettlementForm({
  processor,
  banks,
  onDone,
}: {
  processor: FinancialAccount
  banks: FinancialAccount[]
  onDone: () => void
}) {
  const [bankId, setBankId] = useState(processor.settlement_account_id ?? banks[0]?.id ?? '')
  const [around, setAround] = useState(today())
  const [selected, setSelected] = useState<SettlementCandidate | null>(null)
  const [fee, setFee] = useState('')
  const [feeTaxRate, setFeeTaxRate] = useState(feeTaxOption(processor.fee_tax_rate))
  const [reference, setReference] = useState('')
  const [confirmDuplicate, setConfirmDuplicate] = useState(false)
  const [reason, setReason] = useState('')
  const [preview, setPreview] = useState<LinkedSettlementPreview | null>(null)
  const [error, setError] = useState<string | null>(null)

  const { data: candidates, isLoading } = useQuery({
    queryKey: ['settlement-candidates', processor.id, bankId, around],
    queryFn: async () =>
      (
        await api.get<SettlementCandidates>(`/accounts/${processor.id}/settlement-candidates`, {
          params: { bank_account_id: bankId, start: shiftDays(around, -5), end: shiftDays(around, 5) },
        })
      ).data,
    enabled: Boolean(bankId && around),
  })

  function payload() {
    return {
      transaction_id: selected!.transaction_id,
      fee_amount: fee || '0',
      fee_tax_rate: feeTaxRate,
      bank_account_id: bankId,
    }
  }

  const previewMutation = useMutation({
    mutationFn: async () =>
      (await api.post<LinkedSettlementPreview>(`/accounts/${processor.id}/settlements/linked/preview`, payload())).data,
    onSuccess: (data) => {
      setPreview(data)
      setError(null)
    },
    onError: (err) => {
      setPreview(null)
      setError(errorMessage(err))
    },
  })

  const linkMutation = useMutation({
    mutationFn: async () => {
      await api.post(`/accounts/${processor.id}/settlements/linked`, {
        ...payload(),
        reference: reference || null,
        reason: reason || null,
        confirm_duplicate_income: confirmDuplicate,
      })
    },
    onSuccess: () => {
      setSelected(null)
      setPreview(null)
      setFee('')
      setReason('')
      setConfirmDuplicate(false)
      setError(null)
      onDone()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  function choose(item: SettlementCandidate) {
    setSelected(item)
    setPreview(null)
    setConfirmDuplicate(false)
    const rate = Number(processor.fee_rate ?? 0)
    // Neto = bruto × (1 − tasa): la comisión sugerida sale del neto.
    if (rate > 0 && rate < 1) setFee(((Number(item.amount) / (1 - rate)) * rate).toFixed(2))
  }

  const duplicate = preview?.requires_confirmation ?? false
  const canLink =
    preview !== null && preview.enough && (!duplicate || (confirmDuplicate && reason.trim().length >= 10))

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">
        Elige el movimiento del banco que es este depósito. Si es un traspaso de {processor.name}, sólo se registra la
        comisión. Si se capturó como venta, se cancela esa venta (ya estaba al bruto en {processor.name}) y se registra
        el traspaso en su lugar.
      </p>
      <div className="grid grid-cols-2 gap-4">
        <SelectInput
          label="Banco"
          options={banks.map((bank) => ({ value: bank.id, label: bank.name }))}
          value={bankId}
          onChange={(event) => {
            setBankId(event.target.value)
            setSelected(null)
            setPreview(null)
          }}
        />
        <TextInput
          label="Fecha aproximada del depósito"
          type="date"
          max={today()}
          value={around}
          hint="Se buscan cinco días antes y después."
          onChange={(event) => {
            setAround(event.target.value)
            setSelected(null)
            setPreview(null)
          }}
        />
      </div>
      {isLoading ? (
        <p className="text-sm text-muted">Buscando…</p>
      ) : (
        <CandidateTable items={candidates?.items ?? []} selected={selected?.transaction_id} onSelect={choose} />
      )}
      {selected ? (
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault()
            if (canLink) linkMutation.mutate()
            else previewMutation.mutate()
          }}
        >
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
            <div className="space-y-1">
              <div className="text-[11px] font-semibold tracking-wide text-muted">Neto (ya en el banco)</div>
              <div className="figures py-2.5 text-lg font-semibold text-ink">{formatMoney(selected.amount)}</div>
            </div>
            <TextInput
              label="Comisión"
              type="number"
              min="0"
              step="0.01"
              value={fee}
              onChange={(event) => {
                setFee(event.target.value)
                setPreview(null)
              }}
            />
            <SelectInput
              label="IVA de la comisión"
              options={FEE_TAX_OPTIONS}
              value={feeTaxRate}
              onChange={(event) => {
                setFeeTaxRate(event.target.value)
                setPreview(null)
              }}
            />
          </div>
          <TextInput
            label="Referencia (opcional)"
            placeholder="Folio de la liquidación"
            value={reference}
            onChange={(event) => setReference(event.target.value)}
          />
          {preview ? <LinkPreviewPanel preview={preview} /> : null}
          {duplicate ? (
            <div className="space-y-3">
              <TextInput
                label="Motivo"
                required
                minLength={10}
                placeholder="El depósito de NetPay se capturó como venta"
                value={reason}
                onChange={(event) => setReason(event.target.value)}
              />
              <label className="flex cursor-pointer items-center gap-1.5 text-sm">
                <input
                  type="checkbox"
                  checked={confirmDuplicate}
                  onChange={(event) => setConfirmDuplicate(event.target.checked)}
                  className="h-4 w-4 accent-[hsl(var(--accent))]"
                />
                Confirmo que esta venta es el depósito de {processor.name} y se cancela
              </label>
            </div>
          ) : null}
          {error ? <p className="text-sm text-neg">{error}</p> : null}
          <div className="flex justify-end gap-2">
            {preview === null ? (
              <Button type="submit" disabled={previewMutation.isPending}>
                {previewMutation.isPending ? 'Calculando…' : 'Ver qué se registra'}
              </Button>
            ) : (
              <Button type="submit" disabled={!canLink || linkMutation.isPending}>
                {linkMutation.isPending ? 'Registrando…' : 'Registrar liquidación'}
              </Button>
            )}
          </div>
        </form>
      ) : null}
    </div>
  )
}
