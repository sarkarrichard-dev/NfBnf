import { useMemo, useState } from 'react'
import { cn } from '../../lib/cn'
import { fx } from '../../lib/theme'
import { istTodayDate } from '../../lib/ist'
import {
  useCompanyImpact,
  useDriverImpact,
  useLinkMapMeta,
  useSectorImpact,
  type ImpactRow,
  type LinkCheck,
} from '../../hooks/useLinkMap'

type Mode = 'company' | 'sector' | 'driver'

const MODES: { id: Mode; label: string; hint: string }[] = [
  { id: 'company', label: 'If a company rises', hint: 'Who benefits or suffers alongside it' },
  { id: 'sector', label: 'If a sector rallies', hint: 'Which stocks outside it follow or fall' },
  { id: 'driver', label: 'If something happens', hint: 'Crude, rupee, rates, monsoon…' },
]

const CHECK_STYLE: Record<LinkCheck['verdict'], string> = {
  CONFIRMED: 'bg-[var(--up)]/15 text-[var(--up)]',
  MODERATE: 'bg-[var(--warn)]/15 text-[var(--warn)]',
  NOT_SUPPORTED: 'bg-white/[0.05] text-slate-400',
  CONTRADICTED: 'bg-[var(--down)]/15 text-[var(--down)]',
  INSUFFICIENT: 'bg-white/[0.05] text-slate-500',
}

const inputCls =
  'rounded-sm border border-[var(--hair)] bg-[var(--ground)] px-2.5 py-1.5 text-sm text-slate-100 ' +
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--acc)]/70'

function CheckBadge({ c }: { c?: LinkCheck }) {
  if (!c) return <span className="text-slate-600">—</span>
  const detail =
    c.verdict === 'INSUFFICIENT'
      ? `only ${c.n} days of data`
      : `${c.n} obs · corr ${c.corr ?? '?'} · t ${c.t ?? '?'}`
  return (
    <span
      title={detail}
      className={cn(
        'rounded-sm px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide',
        CHECK_STYLE[c.verdict],
      )}
    >
      {c.verdict.replace('_', ' ').toLowerCase()}
    </span>
  )
}

function ImpactTable({ title, rows, tone }: { title: string; rows: ImpactRow[]; tone: 'up' | 'down' }) {
  return (
    <section className={cn(fx.panel, 'p-4')}>
      <div className="mb-2 flex items-baseline justify-between">
        <h3 className="text-sm font-bold text-slate-100">{title}</h3>
        <span className="font-mono text-[11px] text-slate-500">{rows.length}</span>
      </div>
      {rows.length === 0 ? (
        <p className="text-xs text-slate-500">Nothing in the map yet.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-[13px]">
            <thead>
              <tr className="font-mono text-[10px] uppercase tracking-[0.09em] text-slate-500">
                <th className="py-1 pr-3 font-medium">Stock</th>
                <th className="py-1 pr-3 font-medium">Link</th>
                <th className="py-1 pr-3 font-medium">Why</th>
                <th className="py-1 font-medium">Price check</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.symbol} className="border-t border-[var(--hair-soft)] align-top">
                  <td className="py-1.5 pr-3">
                    <div className="font-mono font-semibold text-slate-100">{r.symbol}</div>
                    <div className="text-[11px] text-slate-500">{r.sector}</div>
                  </td>
                  <td className="py-1.5 pr-3 whitespace-nowrap">
                    <div
                      className={cn(
                        'font-mono text-xs tabular-nums',
                        tone === 'up' ? 'text-[var(--up)]' : 'text-[var(--down)]',
                      )}
                    >
                      {r.strength} · {Math.abs(r.score).toFixed(2)}
                    </div>
                    <div className="text-[11px] text-slate-500">
                      {r.hops === 0 ? 'direct' : r.hops === 1 ? 'direct link' : `${r.hops} steps`}
                    </div>
                  </td>
                  <td className="py-1.5 pr-3 text-slate-300">
                    {r.why}
                    {r.hops > 1 ? (
                      <div className="font-mono text-[11px] text-slate-500">{r.via}</div>
                    ) : null}
                  </td>
                  <td className="py-1.5">
                    <CheckBadge c={r.check} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function Results({ rows, loading, error }: { rows: ImpactRow[] | undefined; loading: boolean; error: unknown }) {
  if (error) {
    return <p className="text-sm text-[var(--down)]">{error instanceof Error ? error.message : 'Failed to load'}</p>
  }
  if (!rows) return <p className="text-xs text-slate-500">{loading ? 'Loading…' : 'Pick something above.'}</p>
  const up = rows.filter((r) => r.direction === 'up')
  const down = rows.filter((r) => r.direction === 'down')
  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <ImpactTable title="Likely to rise too" rows={up} tone="up" />
      <ImpactTable title="Likely to fall (or lose out)" rows={down} tone="down" />
    </div>
  )
}

export function LinkMapPage() {
  const meta = useLinkMapMeta()
  const [mode, setMode] = useState<Mode>('company')
  const [symbol, setSymbol] = useState('MARUTI')
  const [query, setQuery] = useState('MARUTI')
  const [sector, setSector] = useState('Real Estate')
  const [driver, setDriver] = useState('crude_up')
  const [hops, setHops] = useState(2)

  const company = useCompanyImpact(mode === 'company' ? symbol : '', hops)
  const sectorQ = useSectorImpact(mode === 'sector' ? sector : '', hops)
  const driverQ = useDriverImpact(mode === 'driver' ? driver : '')

  const stocks = meta.data?.stocks
  const matches = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q || !stocks) return []
    return stocks
      .filter((s) => s.symbol.toLowerCase().includes(q) || s.name.toLowerCase().includes(q))
      .slice(0, 8)
  }, [query, stocks])

  const m = meta.data
  const driverMirrors = m?.drivers ?? []

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap gap-2">
        {MODES.map((x) => (
          <button
            key={x.id}
            type="button"
            onClick={() => setMode(x.id)}
            className={cn(
              'rounded-sm border-b-2 px-3 py-1.5 text-sm font-medium',
              mode === x.id ? fx.tabActive : fx.tabIdle,
            )}
          >
            {x.label}
          </button>
        ))}
      </div>

      <section className={cn(fx.panel, 'p-4')}>
        <p className="mb-3 text-xs text-slate-400">{MODES.find((x) => x.id === mode)?.hint}</p>
        <div className="flex flex-wrap items-start gap-3">
          {mode === 'company' ? (
            <div className="relative">
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search symbol or name"
                aria-label="Search company"
                className={cn(inputCls, 'w-64')}
              />
              {matches.length > 0 && query.toUpperCase() !== symbol ? (
                <ul className="absolute z-10 mt-1 w-64 rounded-sm border border-[var(--hair)] bg-[var(--panel)] shadow-lg">
                  {matches.map((s) => (
                    <li key={s.symbol}>
                      <button
                        type="button"
                        onClick={() => {
                          setSymbol(s.symbol)
                          setQuery(s.symbol)
                        }}
                        className="flex w-full justify-between gap-2 px-2.5 py-1.5 text-left text-sm hover:bg-white/[0.05]"
                      >
                        <span className="font-mono font-semibold text-slate-100">{s.symbol}</span>
                        <span className="truncate text-xs text-slate-500">{s.name}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
          {mode === 'sector' ? (
            <select value={sector} onChange={(e) => setSector(e.target.value)} aria-label="Sector" className={inputCls}>
              {m?.sectors.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name} ({s.stocks})
                </option>
              ))}
            </select>
          ) : null}
          {mode === 'driver' ? (
            <select value={driver} onChange={(e) => setDriver(e.target.value)} aria-label="Driver" className={inputCls}>
              {driverMirrors.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.label}
                </option>
              ))}
            </select>
          ) : null}
          {mode !== 'driver' ? (
            <label className="flex items-center gap-2 text-xs text-slate-400">
              Reach
              <select
                value={hops}
                onChange={(e) => setHops(Number(e.target.value))}
                aria-label="How many steps out"
                className={inputCls}
              >
                <option value={1}>direct links only</option>
                <option value={2}>direct + one step further</option>
                <option value={3}>up to three steps</option>
              </select>
            </label>
          ) : null}
        </div>

        {mode === 'company' && company.data ? (
          <p className="mt-3 text-xs text-slate-400">
            <span className="font-semibold text-slate-200">{company.data.name}</span> · {company.data.sector}
            {company.data.drivers.length ? (
              <>
                {' · moved by: '}
                {company.data.drivers.map((d) => `${d.label} (${d.sign > 0 ? '+' : '−'})`).join(', ')}
              </>
            ) : null}
          </p>
        ) : null}
        {mode === 'sector' && sectorQ.data ? (
          <p className="mt-3 text-xs text-slate-400">
            Members: {sectorQ.data.members.map((x) => x.symbol).join(', ')}
            {sectorQ.data.by_sector.length ? (
              <>
                {' · most affected sectors: '}
                {sectorQ.data.by_sector
                  .slice(0, 4)
                  .map((s) => `${s.sector} (${s.score > 0 ? '+' : '−'}${Math.abs(s.score).toFixed(2)})`)
                  .join(', ')}
              </>
            ) : null}
          </p>
        ) : null}
        {mode === 'driver' && driverQ.data ? (
          <p className="mt-3 text-xs text-slate-400">{driverQ.data.note}</p>
        ) : null}
      </section>

      {mode === 'company' ? (
        <Results rows={company.data?.impact} loading={company.isFetching} error={company.error} />
      ) : null}
      {mode === 'sector' ? (
        <Results rows={sectorQ.data?.impact} loading={sectorQ.isFetching} error={sectorQ.error} />
      ) : null}
      {mode === 'driver' ? (
        <Results rows={driverQ.data?.impact} loading={driverQ.isFetching} error={driverQ.error} />
      ) : null}

      <p className="font-mono text-[11px] leading-relaxed text-slate-500">
        {m
          ? `${m.counts.stocks} stocks · ${m.counts.links} company links · ${m.counts.sector_links} sector links · ${m.counts.driver_effects} driver effects. `
          : ''}
        Links are hand-written and unverified until the price check has run
        {m?.validation
          ? ` (last run ${istTodayDate(new Date(m.validation.generated))}: ${m.validation.links_checked} links, ${m.validation.effects_checked} driver effects checked).`
          : ' (not run yet — python -m scripts.linkmap_validate). '}{' '}
        “Link” strength is relative, not a forecast of a percent move.
      </p>
    </div>
  )
}
