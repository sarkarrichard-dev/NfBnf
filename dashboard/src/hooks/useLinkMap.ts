import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'

export type LinkCheck = {
  n: number
  verdict: 'CONFIRMED' | 'MODERATE' | 'NOT_SUPPORTED' | 'CONTRADICTED' | 'INSUFFICIENT'
  corr?: number
  t?: number
  hit_when_src_up?: number | null
  beta?: number
}

export type ImpactRow = {
  symbol: string
  name: string
  sector: string
  score: number
  direction: 'up' | 'down'
  strength: 'strong' | 'moderate' | 'weak'
  hops: number
  via: string
  why: string
  paths: number
  check?: LinkCheck
}

export type LinkMapMeta = {
  sectors: { name: string; stocks: number }[]
  drivers: { id: string; label: string; proxy: string | null }[]
  stocks: { symbol: string; name: string; sector: string }[]
  counts: { stocks: number; links: number; sector_links: number; driver_effects: number }
  validation: { generated: string; links_checked: number; effects_checked: number } | null
}

export type CompanyImpact = {
  symbol: string
  name: string
  sector: string
  same_sector: string[]
  impact: ImpactRow[]
  drivers: { driver: string; label: string; sign: number; strength: number; note: string }[]
}

export type SectorImpact = {
  sector: string
  members: { symbol: string; name: string }[]
  impact: ImpactRow[]
  by_sector: { sector: string; score: number; stocks: number }[]
}

export type DriverImpact = { driver: string; label: string; note: string; impact: ImpactRow[] }

const STALE = 5 * 60_000

export function useLinkMapMeta() {
  return useQuery({
    queryKey: ['linkmap', 'meta'],
    queryFn: () => api<LinkMapMeta>('/api/investing/linkmap/meta'),
    staleTime: STALE,
  })
}

export function useCompanyImpact(symbol: string, hops: number) {
  return useQuery({
    queryKey: ['linkmap', 'company', symbol, hops],
    queryFn: () =>
      api<CompanyImpact>(
        `/api/investing/linkmap/company?symbol=${encodeURIComponent(symbol)}&hops=${hops}`,
      ),
    enabled: !!symbol,
    staleTime: STALE,
    placeholderData: keepPreviousData,
  })
}

export function useSectorImpact(name: string, hops: number) {
  return useQuery({
    queryKey: ['linkmap', 'sector', name, hops],
    queryFn: () =>
      api<SectorImpact>(
        `/api/investing/linkmap/sector?name=${encodeURIComponent(name)}&hops=${hops}`,
      ),
    enabled: !!name,
    staleTime: STALE,
    placeholderData: keepPreviousData,
  })
}

export function useDriverImpact(id: string) {
  return useQuery({
    queryKey: ['linkmap', 'driver', id],
    queryFn: () => api<DriverImpact>(`/api/investing/linkmap/driver?id=${encodeURIComponent(id)}`),
    enabled: !!id,
    staleTime: STALE,
    placeholderData: keepPreviousData,
  })
}

export type PriceSummary =
  | {
      last: number
      as_of: string
      chg_1d: number | null
      chg_5d: number | null
      chg_1m: number | null
      series: number[]
      error?: undefined
    }
  | { error: string }

export type PricesResponse = {
  available: boolean
  reason: string | null
  prices: Record<string, PriceSummary>
  pending: string[]
}

/** Real Dhan daily prices. Re-polls every few seconds while the server is still
 *  filling in symbols, then settles to a slow refresh (the server caches 10 min). */
export function usePrices(symbols: string[]) {
  const key = [...symbols].sort().join(',')
  return useQuery({
    queryKey: ['linkmap', 'prices', key],
    queryFn: () => api<PricesResponse>(`/api/investing/linkmap/prices?symbols=${encodeURIComponent(key)}`),
    staleTime: 60_000,
    refetchInterval: (q) => {
      if (typeof document !== 'undefined' && document.hidden) return false
      return q.state.data?.pending?.length ? 3_000 : 5 * 60_000
    },
    placeholderData: keepPreviousData,
  })
}

// ---------------------------------------------------------------- outlook (news / results / brain)

export type OutlookReason = {
  kind: 'own' | 'partner' | 'sector' | 'driver' | 'result'
  value: number
  reason: string
  via: string
  title: string | null
  url: string | null
  source: string | null
  published: string | null
}

export type StockOutlook = {
  symbol: string
  name: string
  sector: string
  lean: number
  label: 'lean positive' | 'lean negative' | 'neutral' | 'no signals'
  confidence: 'none' | 'low' | 'medium' | 'high'
  by_kind: Record<string, number>
  reasons: OutlookReason[]
  result: { period: string; label: string; score: number; payload: { reasons?: string[] } } | null
}

export type SectorOutlook = {
  sector: string
  lean: number
  label: StockOutlook['label']
  covered: number
  members: number
  stocks: { symbol: string; name: string; lean: number; label: string; confidence: string }[]
}

export type OutlookHealth = {
  status: 'never_run' | 'alive' | 'stale'
  age_sec: number | null
  brain: 'rules' | 'llm'
  sources: Record<string, 'ok' | 'failed' | 'never'>
  sources_ok: number
  sources_total: number
  counts: { items: number; signals: number; results: number; beats: number; hints: number }
  last_beat: {
    ts: string
    tagged: number
    signals: number
    llm_fallbacks: number
    sources: Record<string, { ok: boolean; error?: string }>
  } | null
}

export function useStockOutlook(symbol: string) {
  return useQuery({
    queryKey: ['outlook', 'stock', symbol],
    queryFn: () => api<StockOutlook>(`/api/investing/outlook/stock?symbol=${encodeURIComponent(symbol)}`),
    enabled: !!symbol,
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  })
}

export function useSectorOutlook(name: string) {
  return useQuery({
    queryKey: ['outlook', 'sector', name],
    queryFn: () => api<SectorOutlook>(`/api/investing/outlook/sector?name=${encodeURIComponent(name)}`),
    enabled: !!name,
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  })
}

export function useOutlookHealth() {
  return useQuery({
    queryKey: ['outlook', 'health'],
    queryFn: () => api<OutlookHealth>('/api/investing/outlook/health'),
    staleTime: 30_000,
    refetchInterval: (q) => (typeof document !== 'undefined' && document.hidden ? false : q.state.data ? 60_000 : 5_000),
  })
}

/** Run one heartbeat now, then refresh everything the outlook shows. */
export function useRunHeartbeat() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => api<unknown>('/api/investing/outlook/beat', { method: 'POST' }),
    onSettled: () => qc.invalidateQueries({ queryKey: ['outlook'] }),
  })
}
