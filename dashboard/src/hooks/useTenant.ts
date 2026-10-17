import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { api } from '../lib/api'
import { usePollMs } from './usePageVisible'

export type TenantNoticeItem = {
  level: 'paused' | 'tightened' | 'stopped'
  headline: string
  detail: string
}

export type TenantExposure = {
  level: 'normal' | 'tightened' | 'stopped'
  headline: string | null
  detail: string | null
  configured_lots: number | null
  effective_lots: number | null
  lost_rupees: number | null
  limit_rupees: number | null
  used_pct: number | null
}

export type TenantStatus = {
  tenant_id: string
  own_home: boolean
  paused: boolean
  paused_at: string | null
  limits: { max_lots: number | null; max_margin_usd: number | null; problem: string | null }
  lots_per_trade: number
  notices: TenantNoticeItem[]
  exposure: TenantExposure
}

/** This account's own state: paused flag, size limits and the server's plain-language notices. */
export function useTenant() {
  return useQuery({
    queryKey: ['tenant'],
    queryFn: () => api<TenantStatus>('/api/tenant/status'),
    refetchInterval: usePollMs(20_000),
    placeholderData: keepPreviousData,
  })
}

/** Pause or resume new automated trades. Always posts the absolute target, never a toggle. */
export function useSetPaused() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (paused: boolean) =>
      api<TenantStatus>('/api/tenant/pause', { method: 'POST', body: JSON.stringify({ paused }) }),
    onSuccess: (res) => {
      // the server's answer replaces the cache at once -- no refetch round trip
      qc.setQueryData(['tenant'], res)
      toast.success(res.paused ? 'Automated trading paused' : 'Automated trading resumed')
    },
    onError: () => toast.error("Couldn't change automated trading just now. Please try again."),
  })
}
