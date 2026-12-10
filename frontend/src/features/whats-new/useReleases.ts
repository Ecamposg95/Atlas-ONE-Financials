import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { create } from 'zustand'
import { api } from '@/api/client'
import { useAuthStore } from '@/stores/authStore'
import type { NoticesResponse, ReleasesResponse } from '@/types/api'

/** La marca de «visto» es de cada usuario, no de la empresa: la llave lleva su id. */
function releasesKey(userId: string | undefined) {
  return ['releases', userId ?? 'anon'] as const
}

export function useReleases() {
  const userId = useAuthStore((state) => state.user?.id)
  return useQuery({
    queryKey: releasesKey(userId),
    queryFn: async () => (await api.get<ReleasesResponse>('/releases')).data,
    enabled: Boolean(userId),
    // Las notas sólo cambian con un despliegue.
    staleTime: 30 * 60 * 1000,
    retry: false,
  })
}

/** Lista 4 · 12: avisos previos vigentes (mantenimiento). Se revisan cada 15 minutos. */
export function useNotices() {
  const userId = useAuthStore((state) => state.user?.id)
  return useQuery({
    queryKey: ['releases', 'notices'] as const,
    queryFn: async () => (await api.get<NoticesResponse>('/releases/notices')).data,
    enabled: Boolean(userId),
    staleTime: 15 * 60 * 1000,
    refetchInterval: 15 * 60 * 1000,
    retry: false,
  })
}

export function useUnseenReleases(): number {
  return useReleases().data?.unseen_count ?? 0
}

export function useMarkReleasesSeen() {
  const queryClient = useQueryClient()
  const userId = useAuthStore((state) => state.user?.id)
  return useMutation({
    mutationFn: async () => (await api.post<ReleasesResponse>('/releases/seen')).data,
    onSuccess: (data) => queryClient.setQueryData(releasesKey(userId), data),
  })
}

/** Quién abre el panel: el aviso automático (sólo lo no visto) o el usuario desde el pie o su menú (todo). */
type PanelMode = 'auto' | 'all'

interface WhatsNewState {
  mode: PanelMode | null
  open: (mode?: PanelMode) => void
  close: () => void
}

export const useWhatsNewStore = create<WhatsNewState>((set) => ({
  mode: null,
  open: (mode = 'all') => set({ mode }),
  close: () => set({ mode: null }),
}))
