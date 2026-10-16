import { keepPreviousData, useQuery } from '@tanstack/react-query'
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
