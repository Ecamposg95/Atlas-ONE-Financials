/** Anticipación de "por vencer" (R2·HU-09.d): cuántos días hacia adelante se
 *  ven los pagos y cobros próximos en Inicio y en el filtro "Por vencer". */

import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { TextInput } from '@/components/ui/Field'
import { Card } from '@/components/ui/Table'
import type { ReminderSettings } from '@/types/api'

export function RemindersCard() {
  const queryClient = useQueryClient()
  const [days, setDays] = useState('')
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const { data } = useQuery({
    queryKey: ['reminder-settings'],
    queryFn: async () => (await api.get<ReminderSettings>('/organizations/current/reminders')).data,
  })

  useEffect(() => {
    if (!data) return
    setDays(data.due_soon_days ? String(data.due_soon_days) : '')
  }, [data])

  const save = useMutation({
    mutationFn: async () =>
      (
        await api.patch<ReminderSettings>('/organizations/current/reminders', {
          due_soon_days: days.trim() ? Number(days) : null,
        })
      ).data,
    onSuccess: (saved) => {
      queryClient.setQueryData(['reminder-settings'], saved)
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
      void queryClient.invalidateQueries({ queryKey: ['payables'] })
      void queryClient.invalidateQueries({ queryKey: ['receivables'] })
      setError(null)
      setMessage(
        saved.due_soon_days
          ? `Guardado. "Por vencer" abarca de hoy a ${saved.due_soon_days} ${saved.due_soon_days === 1 ? 'día' : 'días'} adelante.`
          : 'Guardado. "Por vencer" abarca la semana en curso.',
      )
    },
    onError: (err) => {
      setMessage(null)
      setError(errorMessage(err))
    },
  })

  return (
    <Card className="mt-6 max-w-lg">
      <h2 className="font-display text-lg font-semibold">Vencimientos</h2>
      <p className="mt-1 text-sm text-muted">
        Con cuánta anticipación quieres ver lo que vence: los pagos de Inicio y el filtro "Por vencer" de
        cuentas por pagar y por cobrar.
      </p>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          save.mutate()
        }}
        className="mt-4 space-y-3"
      >
        <TextInput
          label="Días de anticipación (vacío = la semana en curso)"
          type="number"
          min="1"
          max="60"
          step="1"
          inputMode="numeric"
          placeholder="7"
          value={days}
          onChange={(event) => setDays(event.target.value)}
          hint="De 1 a 60 días. Lo vencido siempre se ve aparte, como vencido."
        />
        {message ? <p className="text-sm text-pos">{message}</p> : null}
        {error ? <p className="text-sm text-neg">{error}</p> : null}
        <Button type="submit" disabled={save.isPending}>
          Guardar
        </Button>
      </form>
    </Card>
  )
}
