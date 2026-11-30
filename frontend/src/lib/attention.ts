/** Pendientes del día compartidos por Inicio y la navegación: la misma
 *  consulta alimenta «Lo que pide atención hoy» y los contadores del menú. */

import { useQuery } from '@tanstack/react-query'
import { api } from '@/api/client'
import type { DashboardAttention, PendingCashSummary } from '@/types/api'

export function useAttention() {
  return useQuery({
    queryKey: ['dashboard', 'attention'],
    queryFn: async () => (await api.get<DashboardAttention>('/dashboard/attention')).data,
    staleTime: 30_000,
  })
}

/** Cajas de sucursal que hoy no han entregado su corte. */
export function usePendingCash() {
  return useQuery({
    queryKey: ['cash-cuts', 'pending'],
    queryFn: async () => (await api.get<PendingCashSummary>('/cash-cuts/pending')).data,
    staleTime: 30_000,
  })
}
