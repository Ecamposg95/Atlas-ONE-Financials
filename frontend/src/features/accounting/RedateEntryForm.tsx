/** G6b (L3-1): cambiar la fecha de una póliza sin editarla.
 *
 *  La original se queda: recibe su espejo con su fecha y se emite una nueva en
 *  la fecha elegida, con folio de ese mes. Primero se ve cómo quedaría; luego
 *  se confirma. Sólo pólizas manuales y el registro de una cuenta por cobrar.
 */

import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { DateInput } from '@/components/ui/DateInput'
import { PreviewPanel } from '@/features/operations/OperationDetailModal'
import { formatDate, today } from '@/lib/format'
import type { CorrectionPreview, JournalEntry } from '@/types/api'

const REVERSAL_PREFIX = 'reversal:'

/** Lo que el servidor acepta refechar (app/domains/accounting/redate.py). */
export function canRedate(entry: JournalEntry): boolean {
  if (entry.reversed || entry.reversal_of) return false
  if (entry.reference?.startsWith(REVERSAL_PREFIX)) return false
  return entry.source_type === 'manual' || (entry.source_type === 'receivable' && entry.kind === 'DIARIO')
}

export function RedateEntryForm({
  entry,
  onRedated,
}: {
  entry: JournalEntry
  onRedated?: (reissued: JournalEntry) => void
}) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [date, setDate] = useState(entry.date)
  const [reason, setReason] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [preview, setPreview] = useState<{ key: string; data: CorrectionPreview } | null>(null)
  const key = `${date}|${reason.trim()}`
  const previewFresh = preview !== null && preview.key === key
  const invalid = date === entry.date || reason.trim().length < 3

  const showPreview = useMutation({
    mutationFn: async () =>
      (
        await api.post<CorrectionPreview>(`/accounting/journal-entries/${entry.id}/redate`, {
          date,
          reason: reason.trim(),
          dry_run: true,
        })
      ).data,
    onSuccess: (data) => {
      setError(null)
      setPreview({ key, data })
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const redate = useMutation({
    mutationFn: async () =>
      (
        await api.post<JournalEntry>(`/accounting/journal-entries/${entry.id}/redate`, {
          date,
          reason: reason.trim(),
          dry_run: false,
        })
      ).data,
    onSuccess: (reissued) => {
      void queryClient.invalidateQueries({ queryKey: ['accounting'] })
      void queryClient.invalidateQueries({ queryKey: ['journal-entry'] })
      void queryClient.invalidateQueries({ queryKey: ['receivables'] })
      setOpen(false)
      setPreview(null)
      setReason('')
      setError(null)
      onRedated?.(reissued)
    },
    onError: (err) => setError(errorMessage(err)),
  })

  if (!open) {
    return (
      <div className="flex items-center justify-between gap-3">
        <p className="text-xs text-muted">
          ¿Quedó en otro mes? Cambiar la fecha la revierte y la registra de nuevo; nada se edita.
        </p>
        <Button variant="secondary" onClick={() => setOpen(true)}>
          Cambiar fecha
        </Button>
      </div>
    )
  }

  const busy = showPreview.isPending || redate.isPending
  return (
    <div className="space-y-2">
      <div className="grid gap-2 sm:grid-cols-[9rem_1fr]">
        <DateInput
          aria-label="Fecha nueva"
          className="rounded border border-border bg-surface px-2 py-1.5 text-sm"
          value={date}
          max={today()}
          onChange={(e) => setDate(e.target.value)}
        />
        <input
          aria-label="Motivo del cambio de fecha"
          className="rounded border border-border bg-surface px-2 py-1.5 text-sm"
          placeholder="Motivo: queda en el historial"
          value={reason}
          maxLength={500}
          onChange={(e) => setReason(e.target.value)}
        />
      </div>
      <p className="text-xs text-muted">
        {entry.folio} se revierte con fecha {formatDate(entry.date)} y se registra de nuevo
        {date !== entry.date ? ` el ${formatDate(date)}` : ''} con folio de ese mes.
      </p>
      {previewFresh && preview ? <PreviewPanel preview={preview.data} noun="póliza" /> : null}
      {error ? <p className="text-xs text-neg">{error}</p> : null}
      <div className="flex justify-end gap-2">
        <Button
          variant="ghost"
          onClick={() => {
            setOpen(false)
            setPreview(null)
            setError(null)
          }}
        >
          Cancelar
        </Button>
        <Button
          disabled={invalid || busy}
          onClick={() => (previewFresh ? redate.mutate() : showPreview.mutate())}
        >
          {busy ? 'Un momento…' : previewFresh ? 'Confirmar cambio de fecha' : 'Ver cómo quedaría'}
        </Button>
      </div>
    </div>
  )
}
