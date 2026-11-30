import type { PendingCashRow } from '@/types/api'

/** Desde cuándo una caja de sucursal no entrega su efectivo, en palabras. */
export function deliveryAge(row: Pick<PendingCashRow, 'days_without_delivery'>): string {
  const days = row.days_without_delivery
  if (days === null) return 'Nunca ha entregado'
  if (days === 0) return 'Entregó hoy'
  if (days === 1) return 'Entregó ayer'
  return `Sin entregar hace ${days} días`
}

/** La caja más atrasada: la que nunca ha entregado o la de más días. */
export function mostOverdue(rows: PendingCashRow[]): PendingCashRow | null {
  const pending = rows.filter((row) => row.pending)
  if (pending.length === 0) return null
  return pending.reduce((worst, row) => {
    const age = row.days_without_delivery ?? Number.POSITIVE_INFINITY
    const worstAge = worst.days_without_delivery ?? Number.POSITIVE_INFINITY
    if (age !== worstAge) return age > worstAge ? row : worst
    return Number(row.current_balance) > Number(worst.current_balance) ? row : worst
  })
}
