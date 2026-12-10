import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { formatDate, formatMoney } from '@/lib/format'
import { usePermissions } from '@/lib/permissions'
import { confirmDialog } from '@/stores/dialogStore'
import { toast } from '@/stores/toastStore'
import type { FinancialAccount, ProcessorCutoffPreview } from '@/types/api'
import { FEE_TAX_OPTIONS, feeTaxOption } from './SettlementsModal'

/** 0.0350 → "3.5": la tasa se enseña en porcentaje, sin ceros de relleno. */
function percent(rate: string | null): string {
  return rate ? String(Number((Number(rate) * 100).toFixed(2))) : ''
}

/** Configurar un procesador (NetPay): la comisión pactada, en cuántos días
 *  deposita y a qué banco (NP2), y dejarlo en $0 al corte cuando lo anterior
 *  ya está en la apertura del banco (NP1). */
export function ProcessorSettingsModal({
  processor,
  banks,
  onClose,
}: {
  processor: FinancialAccount | null
  banks: FinancialAccount[]
  onClose: () => void
}) {
  return (
    <Modal title={`Configurar · ${processor?.name ?? ''}`} open={processor !== null} onClose={onClose} size="lg">
      {processor ? <ProcessorSettings key={processor.id} processor={processor} banks={banks} onClose={onClose} /> : null}
    </Modal>
  )
}

function ProcessorSettings({
  processor,
  banks,
  onClose,
}: {
  processor: FinancialAccount
  banks: FinancialAccount[]
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const { canWrite, canAccounting } = usePermissions()
  const [form, setForm] = useState({
    fee_rate: percent(processor.fee_rate),
    settlement_days: processor.settlement_days === null ? '' : String(processor.settlement_days),
    settlement_account_id: processor.settlement_account_id ?? '',
    fee_tax_rate: feeTaxOption(processor.fee_tax_rate),
  })
  const [error, setError] = useState<string | null>(null)
  const [reason, setReason] = useState('')
  const [closeError, setCloseError] = useState<string | null>(null)

  function invalidate() {
    void queryClient.invalidateQueries({ queryKey: ['accounts'] })
    void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    void queryClient.invalidateQueries({ queryKey: ['transactions'] })
    void queryClient.invalidateQueries({ queryKey: ['opening'] })
    void queryClient.invalidateQueries({ queryKey: ['cutoff-close', processor.id] })
  }

  const saveMutation = useMutation({
    mutationFn: async () => {
      await api.patch(`/accounts/${processor.id}`, {
        // La tasa se captura en porcentaje (3.5) y viaja como fracción (0.035).
        fee_rate: form.fee_rate === '' ? null : (Number(form.fee_rate) / 100).toFixed(4),
        settlement_days: form.settlement_days === '' ? null : Number(form.settlement_days),
        settlement_account_id: form.settlement_account_id || null,
        fee_tax_rate: form.fee_tax_rate,
      })
    },
    onSuccess: () => {
      invalidate()
      setError(null)
      toast('Comisión y depósito guardados.')
      onClose()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const { data: cutoff, error: cutoffError } = useQuery({
    queryKey: ['cutoff-close', processor.id],
    queryFn: async () => (await api.get<ProcessorCutoffPreview>(`/accounts/${processor.id}/cutoff-close`)).data,
    enabled: canAccounting,
    retry: false,
  })

  const closeMutation = useMutation({
    mutationFn: async () => {
      await api.post(`/accounts/${processor.id}/cutoff-close`, { reason })
    },
    onSuccess: () => {
      invalidate()
      setReason('')
      setCloseError(null)
      toast(`${processor.name} quedó en $0 al corte.`)
    },
    onError: (err) => setCloseError(errorMessage(err)),
  })

  const reverseMutation = useMutation({
    mutationFn: async (payload: { id: string; reason: string }) => {
      await api.post(`/accounts/${processor.id}/cutoff-close/${payload.id}/reverse`, { reason: payload.reason })
    },
    onSuccess: () => {
      invalidate()
      setReason('')
      setCloseError(null)
      toast('Se deshizo el cierre al corte.')
    },
    onError: (err) => setCloseError(errorMessage(err)),
  })

  const rate = Number(form.fee_rate)
  const rateInvalid = form.fee_rate !== '' && (Number.isNaN(rate) || rate < 0 || rate > 100)

  return (
    <div className="space-y-8">
      <form
        onSubmit={(event) => {
          event.preventDefault()
          saveMutation.mutate()
        }}
        className="space-y-4"
      >
        <div>
          <h3 className="text-sm font-semibold text-ink">Comisión y depósito</h3>
          <p className="mt-1 text-sm text-muted">
            La comisión pactada se usa para sugerir la comisión al registrar o conciliar una liquidación. Siempre se
            puede corregir con el reporte del procesador.
          </p>
        </div>
        <div className="grid grid-cols-2 gap-4">
          <TextInput
            label="Comisión pactada (%)"
            type="number"
            min="0"
            max="100"
            step="0.01"
            placeholder="3.5"
            disabled={!canWrite}
            value={form.fee_rate}
            onChange={(event) => setForm({ ...form, fee_rate: event.target.value })}
          />
          <TextInput
            label="Deposita en (días)"
            type="number"
            min="0"
            max="365"
            step="1"
            placeholder="1"
            disabled={!canWrite}
            value={form.settlement_days}
            onChange={(event) => setForm({ ...form, settlement_days: event.target.value })}
          />
        </div>
        <SelectInput
          label="Banco donde liquida"
          placeholder="Elige el banco"
          disabled={!canWrite}
          options={banks.map((bank) => ({ value: bank.id, label: bank.name }))}
          value={form.settlement_account_id}
          onChange={(event) => setForm({ ...form, settlement_account_id: event.target.value })}
        />
        <SelectInput
          label="IVA de la comisión (por omisión)"
          disabled={!canWrite}
          options={FEE_TAX_OPTIONS}
          value={form.fee_tax_rate}
          onChange={(event) => setForm({ ...form, fee_tax_rate: event.target.value })}
          hint="Se propone al liquidar; en cada liquidación se elige según su comprobante. Lo ya registrado no cambia."
        />
        {rateInvalid ? <p className="text-sm text-neg">La comisión va de 0 a 100 %.</p> : null}
        {error ? <p className="text-sm text-neg">{error}</p> : null}
        {canWrite ? (
          <div className="flex justify-end">
            <Button type="submit" disabled={saveMutation.isPending || rateInvalid}>
              {saveMutation.isPending ? 'Guardando…' : 'Guardar'}
            </Button>
          </div>
        ) : null}
      </form>

      {canAccounting ? (
        <section className="space-y-4 border-t border-border pt-6">
          <div>
            <h3 className="text-sm font-semibold text-ink">Dejar en $0 al corte</h3>
            <p className="mt-1 text-sm text-muted">
              Si lo que {processor.name} traía antes de la fecha de corte ya llegó al banco y está en su saldo de
              apertura, aquí se quita del procesador para no contarlo dos veces. Las ventas no cambian y lo cobrado
              desde el corte sigue por liquidar.
            </p>
          </div>

          {cutoff ? (
            <>
              <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm sm:grid-cols-4">
                <div>
                  <dt className="text-xs text-muted">Fecha de corte</dt>
                  <dd className="text-ink">{formatDate(cutoff.cutoff_date)}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted">Traía al corte</dt>
                  <dd className="figures text-ink">
                    {formatMoney(cutoff.active_close ? cutoff.active_close.amount : cutoff.amount)}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-muted">Cobrado desde el corte</dt>
                  <dd className="figures text-ink">{formatMoney(cutoff.after_cutoff)}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted">Por liquidar hoy</dt>
                  <dd className="figures text-ink">{formatMoney(cutoff.current_balance)}</dd>
                </div>
              </dl>

              {cutoff.active_close ? (
                <div className="space-y-3 rounded-panel border border-border p-3">
                  <p className="text-sm text-ink">
                    Cerrado al corte por{' '}
                    <span className="figures font-medium">{formatMoney(cutoff.active_close.amount)}</span> el{' '}
                    {formatDate(cutoff.active_close.created_at.slice(0, 10))}. Motivo: {cutoff.active_close.reason}
                  </p>
                  <TextInput
                    label="Motivo para deshacerlo"
                    placeholder="Por qué se deshace"
                    value={reason}
                    onChange={(event) => setReason(event.target.value)}
                  />
                  <div className="flex justify-end">
                    <Button
                      variant="secondary"
                      disabled={reverseMutation.isPending || reason.trim().length < 5}
                      onClick={async () => {
                        const ok = await confirmDialog({
                          title: 'Deshacer el cierre al corte',
                          message: `${processor.name} vuelve a mostrar ${formatMoney(cutoff.active_close!.amount)} por recibir. Se registra la póliza espejo.`,
                          confirmLabel: 'Deshacer cierre',
                          danger: true,
                        })
                        if (ok) reverseMutation.mutate({ id: cutoff.active_close!.id, reason })
                      }}
                    >
                      Deshacer cierre
                    </Button>
                  </div>
                </div>
              ) : cutoff.can_close ? (
                <div className="space-y-3">
                  <TextInput
                    label="Motivo"
                    placeholder="Ej. las ventas de ago-oct ya están en la apertura de BBVA"
                    value={reason}
                    onChange={(event) => setReason(event.target.value)}
                  />
                  <div className="flex justify-end">
                    <Button
                      disabled={closeMutation.isPending || reason.trim().length < 5}
                      onClick={async () => {
                        const ok = await confirmDialog({
                          title: 'Dejar en $0 al corte',
                          message: `Se quitan ${formatMoney(cutoff.amount)} de ${processor.name} al ${formatDate(cutoff.cutoff_date)}. Quedan ${formatMoney(cutoff.after_cutoff)} por liquidar.`,
                          confirmLabel: 'Dejar en $0',
                        })
                        if (ok) closeMutation.mutate()
                      }}
                    >
                      {closeMutation.isPending ? 'Cerrando…' : `Quitar ${formatMoney(cutoff.amount)} al corte`}
                    </Button>
                  </div>
                </div>
              ) : (
                <p className="text-sm text-muted">{processor.name} no trae saldo al corte: no hay nada que quitar.</p>
              )}
            </>
          ) : cutoffError ? (
            <p className="text-sm text-muted">{errorMessage(cutoffError)}</p>
          ) : null}
          {closeError ? <p className="text-sm text-neg">{closeError}</p> : null}
        </section>
      ) : null}
    </div>
  )
}
