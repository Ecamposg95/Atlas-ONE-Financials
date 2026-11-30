import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '@/api/client'
import { deliveryAge, mostOverdue } from '@/features/cash/deliveryAge'
import { formatMoney } from '@/lib/format'
import type { PendingCashSummary } from '@/types/api'

/** Franja ámbar: cajas de sucursal con efectivo que hoy no han entregado su corte. */
export function CashCutStrip() {
  const { data } = useQuery({
    queryKey: ['cash-cuts', 'pending'],
    queryFn: async () => (await api.get<PendingCashSummary>('/cash-cuts/pending')).data,
  })
  if (!data || data.pending_count === 0) return null
  const worst = mostOverdue(data.items)
  return (
    <Link
      to="/caja"
      className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-panel border border-warn/40 bg-warn/[0.06] px-4 py-2.5 text-[13px] hover:bg-warn/10"
    >
      <span className="font-medium text-warn">
        {data.pending_count === 1 ? '1 caja sin entregar hoy' : `${data.pending_count} cajas sin entregar hoy`}
        {' · '}
        <span className="figures">{formatMoney(data.pending_amount)}</span>
      </span>
      {worst ? (
        <span className="text-ink-soft">
          {worst.account_name}: {deliveryAge(worst).toLowerCase()}
        </span>
      ) : null}
      <span className="ml-auto font-medium text-accent">Cortar y entregar →</span>
    </Link>
  )
}
