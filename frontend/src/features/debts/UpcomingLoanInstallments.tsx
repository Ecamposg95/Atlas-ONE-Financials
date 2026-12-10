/** Cuotas de préstamos por vencer, en Por pagar (L4-7).
 *
 *  Sólo lectura: no son cuentas por pagar. La deuda ya vive en el préstamo
 *  (2300); crear una cuenta por pagar por cuota la contaría dos veces. Se
 *  pagan desde Patrimonio → Préstamos. */

import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '@/api/client'
import { formatDate, formatMoney } from '@/lib/format'
import type { LoanInstallment, Page } from '@/types/api'

export function UpcomingLoanInstallments() {
  const { data } = useQuery({
    queryKey: ['loans', 'upcoming'],
    queryFn: async () => (await api.get<Page<LoanInstallment>>('/loans/upcoming?days=45')).data,
  })
  const items = data?.items ?? []
  if (items.length === 0) return null

  return (
    <div className="panel mb-4 p-4">
      <div className="mb-2 flex items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-ink">Cuotas de préstamos por vencer</h2>
        <Link to="/patrimonio?vista=prestamos" className="text-xs text-muted underline">
          Pagar desde Préstamos
        </Link>
      </div>
      <p className="mb-2 text-xs text-muted">
        Son para que las tengas a la vista: no se suman a lo que debes aquí porque la deuda ya está
        en el préstamo.
      </p>
      <ul className="divide-y divide-border text-sm">
        {items.map((item) => (
          <li key={`${item.loan_id}-${item.number}`} className="flex items-center justify-between gap-3 py-1.5">
            <span>
              <span className="font-medium">{item.lender}</span>
              <span className="text-muted">
                {' '}
                · cuota {item.number} de {item.term_months}
                {item.contract_folio ? ` · ${item.contract_folio}` : ''}
              </span>
            </span>
            <span className="flex items-center gap-3">
              <span className={item.overdue ? 'text-neg' : 'text-muted'}>
                {item.overdue ? 'Vencida ' : ''}
                {formatDate(item.due_date)}
              </span>
              <span className="figures">{formatMoney(item.total)}</span>
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}
