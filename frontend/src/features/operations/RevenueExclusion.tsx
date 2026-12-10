/** L4-12: excluir un ingreso suelto de ventas e ingresos operativos, o volver
 *  a incluirlo. Es una etiqueta de reporte: el movimiento, el saldo y la póliza
 *  no cambian. Sólo dueño, administrador o contador; queda en el historial. */

import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { TextInput } from '@/components/ui/Field'
import { usePermissions } from '@/lib/permissions'

export function RevenueExclusion({
  incomeId,
  status,
  excluded,
  reason,
  onSaved,
}: {
  incomeId: string
  status: string
  excluded: boolean
  reason: string | null | undefined
  onSaved: () => void
}) {
  const { canAccounting } = usePermissions()
  const [open, setOpen] = useState(false)
  const [motive, setMotive] = useState('')
  const [error, setError] = useState<string | null>(null)
  const mutation = useMutation({
    mutationFn: async (exclude: boolean) =>
      api.post(`/income/${incomeId}/exclude-from-revenue`, {
        exclude,
        reason: exclude ? motive.trim() : null,
      }),
    onSuccess: () => {
      setError(null)
      setOpen(false)
      setMotive('')
      onSaved()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  if (status === 'CANCELLED') return null
  if (!excluded && !canAccounting) return null

  return (
    <div className="mt-4 rounded-lg border border-border px-3 py-2.5 text-sm">
      {excluded ? (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <span className="rounded-full bg-surface-2 px-1.5 py-0.5 text-[11px] font-medium text-muted">
              Excluido de ventas
            </span>
            {reason ? <p className="mt-1 text-xs text-muted">Motivo: {reason}</p> : null}
            <p className="mt-1 text-xs text-muted">
              No cuenta en ventas ni en ingresos operativos. El dinero y la contabilidad no cambian.
            </p>
          </div>
          {canAccounting ? (
            <Button variant="secondary" disabled={mutation.isPending} onClick={() => mutation.mutate(false)}>
              Volver a incluir
            </Button>
          ) : null}
        </div>
      ) : open ? (
        <form
          className="space-y-2"
          onSubmit={(event) => {
            event.preventDefault()
            mutation.mutate(true)
          }}
        >
          <TextInput
            label="¿Por qué no es venta?"
            required
            maxLength={500}
            value={motive}
            onChange={(event) => setMotive(event.target.value)}
          />
          <p className="text-xs text-muted">
            Sale de ventas e ingresos operativos. No se borra el movimiento ni cambian el saldo ni la contabilidad.
            Se puede volver a incluir.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancelar
            </Button>
            <Button type="submit" disabled={mutation.isPending || !motive.trim()}>
              Excluir de ventas
            </Button>
          </div>
        </form>
      ) : (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs text-muted">¿Este ingreso no es una venta del negocio?</span>
          <Button variant="ghost" onClick={() => setOpen(true)}>
            Excluir de ventas
          </Button>
        </div>
      )}
      {error ? <p className="mt-2 text-xs text-neg">{error}</p> : null}
    </div>
  )
}
