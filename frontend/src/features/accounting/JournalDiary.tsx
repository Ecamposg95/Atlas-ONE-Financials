/** Libro diario maestro-detalle: la lista a la izquierda, la póliza a la derecha.
 *
 *  Sin modal: un contador revisa pólizas en serie, y abrir-cerrar-abrir es
 *  fricción pura. La selección vive en la URL (?poliza=) para poder compartir
 *  "mira esta póliza" con un enlace. En pantallas angostas el detalle entra
 *  como panel deslizante y la lista nunca pierde su scroll.
 */

import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { TableFooter } from '@/components/ui/Pagination'
import { formatDate, formatMoney, today } from '@/lib/format'
import type { JournalEntry, Page } from '@/types/api'
import { DateInput } from '@/components/ui/DateInput'
import { RedateEntryForm, canRedate } from '@/features/accounting/RedateEntryForm'

const SOURCE_LABELS: Record<string, string> = {
  income: 'Ingreso',
  expense: 'Gasto',
  receivable: 'Cuenta por cobrar',
  payable: 'Cuenta por pagar',
  transfer: 'Traspaso',
  financial_account: 'Saldo inicial',
  fixed_asset: 'Activo fijo',
  depreciation: 'Depreciación',
  loan: 'Préstamo',
  loan_payment: 'Pago de préstamo',
  manual: 'Póliza manual',
  opening: 'Apertura',
  year_close: 'Cierre anual',
}

/** Orígenes que se revierten a mano desde aquí (rules.HAND_REVERSIBLE_SOURCES). */
const HAND_REVERSIBLE = new Set(['manual', 'opening'])

/** Marca que Atlas Financials pone en `reference` al revertir; no es una referencia del usuario. */
const REVERSAL_PREFIX = 'reversal:'

/** Abre otra póliza en el diario. `dateIso` null: fecha desconocida, se busca en todo el libro. */
type NavigateToEntry = (id: string, dateIso: string | null) => void

const linkClass = 'figures underline underline-offset-2 hover:text-ink'

function EntryDetail({
  entry,
  accountLabel,
  onClose,
  onReversed,
  onNavigate,
}: {
  entry: JournalEntry
  accountLabel: (id: string) => string
  onClose?: () => void
  onReversed?: (reversal: JournalEntry) => void
  onNavigate: NavigateToEntry
}) {
  const queryClient = useQueryClient()
  const [reversing, setReversing] = useState(false)
  const [date, setDate] = useState(today())
  const [reason, setReason] = useState('')
  const [error, setError] = useState<string | null>(null)
  const total = entry.lines.reduce((sum, line) => sum + Number(line.debit), 0)
  const canReverse =
    entry.source_type !== null && HAND_REVERSIBLE.has(entry.source_type) && !entry.reversed && !entry.reversal_of

  // El reverso de una apertura lleva la fecha de la apertura (lo fija el servidor).
  const isOpening = entry.source_type === 'opening'
  const reverseDate = isOpening ? entry.date : date

  const reverse = useMutation({
    mutationFn: async () =>
      (
        await api.post<JournalEntry>(`/accounting/journal-entries/${entry.id}/reverse`, {
          date: reverseDate,
          description: reason.trim() || null,
        })
      ).data,
    onSuccess: (reversal) => {
      void queryClient.invalidateQueries({ queryKey: ['accounting'] })
      setReversing(false)
      setReason('')
      setError(null)
      onReversed?.(reversal)
    },
    onError: (err) => setError(errorMessage(err)),
  })
  return (
    <div className="flex h-full flex-col rounded-xl border border-border bg-surface shadow-card">
      <div className="flex items-start justify-between gap-3 border-b border-border px-5 py-4">
        <div className="min-w-0">
          <div className="figures text-sm font-semibold">{entry.folio}</div>
          <p className="mt-0.5 text-sm">{entry.description}</p>
          <p className="mt-1 text-xs text-muted">
            {formatDate(entry.date)}
            {entry.source_type
              ? ` · ${SOURCE_LABELS[entry.source_type] ?? entry.source_type}`
              : ''}
            {entry.reference && !entry.reference.startsWith(REVERSAL_PREFIX) ? ` · Ref. ${entry.reference}` : ''}
          </p>
          {entry.reversed_by ? (
            <p className="mt-1 text-xs font-medium text-neg">
              Revertida por{' '}
              <button
                type="button"
                className={linkClass}
                onClick={() => onNavigate(entry.reversed_by!.id, entry.reversed_by!.date)}
              >
                {entry.reversed_by.folio}
              </button>
            </p>
          ) : entry.reversal_of ? (
            <p className="mt-1 text-xs font-medium text-muted">
              Reverso de{' '}
              {entry.reversal_of_folio ? (
                // La fecha de la original no viaja: se busca en todo el libro.
                <button type="button" className={linkClass} onClick={() => onNavigate(entry.reversal_of!, null)}>
                  {entry.reversal_of_folio}
                </button>
              ) : (
                'otra póliza'
              )}
            </p>
          ) : null}
        </div>
        {onClose ? (
          <button
            type="button"
            onClick={onClose}
            aria-label="Cerrar detalle"
            className="rounded-lg p-1.5 text-muted transition-colors hover:bg-surface-2 hover:text-ink lg:hidden"
          >
            ✕
          </button>
        ) : null}
      </div>
      <div className="flex-1 overflow-y-auto px-5 py-4">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-[11px] uppercase tracking-wider text-muted">
              <th className="pb-1.5 text-left font-semibold">Cuenta</th>
              <th className="pb-1.5 text-right font-semibold">Cargo</th>
              <th className="pb-1.5 text-right font-semibold">Abono</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {entry.lines.map((line) => (
              <tr key={line.id}>
                <td className="py-2">
                  {accountLabel(line.account_id)}
                  {line.description ? (
                    <span className="block text-xs text-muted">{line.description}</span>
                  ) : null}
                </td>
                <td className="figures whitespace-nowrap py-2 pl-3 text-right align-top">
                  {Number(line.debit) > 0 ? formatMoney(line.debit) : '—'}
                </td>
                <td className="figures whitespace-nowrap py-2 pl-3 text-right align-top">
                  {Number(line.credit) > 0 ? formatMoney(line.credit) : '—'}
                </td>
              </tr>
            ))}
            <tr className="border-t-2 border-ink/70 font-semibold">
              <td className="py-2">
                Cuadra
                <span className="ml-2 text-xs font-medium text-pos">cargos = abonos ✓</span>
              </td>
              <td className="figures whitespace-nowrap py-2 pl-3 text-right">{formatMoney(total)}</td>
              <td className="figures whitespace-nowrap py-2 pl-3 text-right">{formatMoney(total)}</td>
            </tr>
          </tbody>
        </table>

        {canReverse ? (
          <div className="mt-4 border-t border-border pt-3">
            {reversing ? (
              <div className="space-y-2">
                <div className="grid gap-2 sm:grid-cols-[9rem_1fr]">
                  {isOpening ? (
                    <p className="self-center text-sm text-muted">
                      Se revierte con fecha <span className="figures">{formatDate(entry.date)}</span>
                    </p>
                  ) : (
                    <DateInput
                      aria-label="Fecha del reverso"
                      className="rounded border border-border bg-surface px-2 py-1.5 text-sm"
                      value={date}
                      min={entry.date}
                      max={today()}
                      onChange={(e) => setDate(e.target.value)}
                    />
                  )}
                  <input
                    aria-label="Motivo del reverso"
                    className="rounded border border-border bg-surface px-2 py-1.5 text-sm"
                    placeholder={`Reverso de ${entry.folio}`}
                    value={reason}
                    maxLength={500}
                    onChange={(e) => setReason(e.target.value)}
                  />
                </div>
                {error ? <p className="text-xs text-neg">{error}</p> : null}
                <div className="flex justify-end gap-2">
                  <Button
                    variant="ghost"
                    onClick={() => {
                      setReversing(false)
                      setError(null)
                    }}
                  >
                    Cancelar
                  </Button>
                  <Button variant="danger" disabled={reverse.isPending} onClick={() => reverse.mutate()}>
                    {reverse.isPending ? 'Revirtiendo…' : 'Confirmar reverso'}
                  </Button>
                </div>
              </div>
            ) : (
              <div className="flex items-center justify-between gap-3">
                <p className="text-xs text-muted">Deshacer es revertir: la original queda y se emite su espejo.</p>
                <Button variant="secondary" onClick={() => setReversing(true)}>
                  Revertir
                </Button>
              </div>
            )}
          </div>
        ) : null}

        {canRedate(entry) ? (
          <div className="mt-4 border-t border-border pt-3">
            <RedateEntryForm entry={entry} onRedated={(reissued) => onNavigate(reissued.id, reissued.date)} />
          </div>
        ) : null}
      </div>
    </div>
  )
}

export function JournalDiary({
  page,
  onOffsetChange,
  accountLabel,
  onReversed,
  onNavigate,
}: {
  page: Page<JournalEntry>
  onOffsetChange: (offset: number) => void
  accountLabel: (id: string) => string
  onReversed?: (reversal: JournalEntry) => void
  onNavigate: NavigateToEntry
}) {
  const [searchParams, setSearchParams] = useSearchParams()
  const listRef = useRef<HTMLDivElement>(null)
  // En angosto el panel sólo se abre por clic: autoseleccionar la primera
  // póliza no debe taparle la lista a nadie.
  const [drawerOpen, setDrawerOpen] = useState(false)

  const entries = page.items
  const requested = searchParams.get('poliza')
  const inPage = requested ? (entries.find((entry) => entry.id === requested) ?? null) : null
  // Una póliza pedida por enlace que no está en esta página se trae por id: el
  // detalle se muestra y la lista no resalta ninguna fila (resaltar una al azar
  // sería peor que no resaltar nada).
  const fetched = useQuery({
    queryKey: ['accounting', 'entry', requested],
    queryFn: async () => (await api.get<JournalEntry>(`/accounting/journal-entries/${requested}`)).data,
    enabled: Boolean(requested) && !inPage,
  })
  // Sin ?poliza= se muestra la primera.
  const selected = requested ? (inPage ?? fetched.data ?? null) : (entries[0] ?? null)

  function select(entry: JournalEntry, fromClick = false) {
    const params = new URLSearchParams(searchParams)
    params.set('poliza', entry.id)
    setSearchParams(params, { replace: true })
    if (fromClick) setDrawerOpen(true)
  }

  // ↑↓ recorre pólizas cuando el foco está en la lista; la fila activa
  // permanece visible sin que la página entera brinque.
  function onKeyDown(event: React.KeyboardEvent) {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    event.preventDefault()
    if (!selected) return
    const index = entries.findIndex((entry) => entry.id === selected.id)
    const next = entries[index + (event.key === 'ArrowDown' ? 1 : -1)]
    if (next) select(next)
  }

  useEffect(() => {
    if (!selected) return
    listRef.current
      ?.querySelector(`[data-entry="${selected.id}"]`)
      ?.scrollIntoView({ block: 'nearest' })
  }, [selected])

  return (
    <div className="lg:grid lg:grid-cols-[minmax(0,1fr)_400px] lg:items-start lg:gap-4">
      <div
        ref={listRef}
        tabIndex={0}
        onKeyDown={onKeyDown}
        aria-label="Pólizas del periodo (↑↓ para navegar)"
        className="overflow-hidden rounded-xl border border-border bg-surface shadow-card outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
      >
        <div className="max-h-[70vh] overflow-y-auto">
          <table className="w-full text-sm">
            <thead className="sticky top-0 z-10 bg-surface">
              <tr className="border-b border-border text-left text-[11px] uppercase tracking-wider text-muted">
                <th className="px-4 py-2.5 font-semibold">Folio</th>
                <th className="px-4 py-2.5 font-semibold">Fecha</th>
                <th className="px-4 py-2.5 font-semibold">Concepto</th>
                <th className="px-4 py-2.5 text-right font-semibold">Importe</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {entries.map((entry) => {
                const active = selected?.id === entry.id
                const total = entry.lines.reduce((sum, line) => sum + Number(line.debit), 0)
                return (
                  <tr
                    key={entry.id}
                    data-entry={entry.id}
                    onClick={() => select(entry, true)}
                    aria-selected={active}
                    className={`cursor-pointer border-l-2 ${
                      active
                        ? 'border-l-accent bg-accent-soft/60'
                        : 'border-l-transparent hover:bg-surface-2/50'
                    }`}
                  >
                    <td className="figures whitespace-nowrap px-4 py-2.5 text-xs text-muted">
                      {entry.folio}
                    </td>
                    <td className="whitespace-nowrap px-4 py-2.5 text-muted">
                      {formatDate(entry.date)}
                    </td>
                    <td className="max-w-[26ch] truncate px-4 py-2.5 font-medium">
                      {entry.description}
                    </td>
                    <td className="figures whitespace-nowrap px-4 py-2.5 text-right">
                      {formatMoney(total)}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
        <TableFooter page={page} onOffsetChange={onOffsetChange} noun="pólizas" />
      </div>

      {/* Escritorio: el detalle acompaña a la lista, pegado arriba. */}
      {selected ? (
        <div className="hidden lg:sticky lg:top-4 lg:block lg:max-h-[78vh]">
          <EntryDetail
            key={selected.id}
            entry={selected}
            accountLabel={accountLabel}
            onReversed={onReversed}
            onNavigate={onNavigate}
          />
        </div>
      ) : null}

      {/* Angosto: panel deslizante sobre la lista, sólo tras un clic. */}
      {selected && drawerOpen ? (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div
            className="absolute inset-0 bg-black/45"
            onClick={() => setDrawerOpen(false)}
            aria-hidden
          />
          <div className="absolute inset-y-0 right-0 w-full max-w-md p-2">
            <EntryDetail
              key={selected.id}
              entry={selected}
              accountLabel={accountLabel}
              onClose={() => setDrawerOpen(false)}
              onReversed={onReversed}
              onNavigate={onNavigate}
            />
          </div>
        </div>
      ) : null}
    </div>
  )
}
