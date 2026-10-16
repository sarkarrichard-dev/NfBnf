import { useEffect, useMemo, useRef, useState } from 'react'
import { cn } from '../../lib/cn'
import { fx } from '../../lib/theme'
import { istTodayDate } from '../../lib/ist'
import {
  useCompanyImpact,
  useDriverImpact,
  useLinkMapMeta,
  useOutlookHealth,
  usePrices,
  useRunHeartbeat,
  useSectorImpact,
  useSectorOutlook,
  useStockOutlook,
  type ImpactRow,
  type LinkCheck,
  type OutlookHealth,
  type PriceSummary,
  type SectorOutlook,
  type StockOutlook,
} from '../../hooks/useLinkMap'
import { Sparkline } from '../Sparkline'

type Target = { kind: 'company' | 'sector' | 'driver'; id: string }

const KIND_TAG: Record<Target['kind'], string> = { company: 'EQ', sector: 'SECTOR', driver: 'DRIVER' }

const W = 780
const H = 540
const CX = W / 2
const CY = H / 2
const MAX_NODES = 30

/** Terminal panel — flat, hairline, a header bar with an amber function tag. */
function Panel({
  tag,
  title,
  right,
  className,
  children,
}: {
  tag: string
  title: string
  right?: React.ReactNode
  className?: string
  children: React.ReactNode
}) {
  return (
    <section className={cn(fx.panel, 'flex min-h-0 flex-col rounded-none', className)}>
      <header className="flex items-center gap-2 border-b border-[var(--hair)] bg-black/30 px-2.5 py-1">
        <span className="bg-[var(--acc)] px-1 font-mono text-[10px] font-bold text-[var(--acc-ink)]">{tag}</span>
        <h2 className="font-mono text-[11px] font-semibold uppercase tracking-[0.1em] text-slate-300">{title}</h2>
        <div className="ml-auto font-mono text-[10px] tabular-nums text-slate-500">{right}</div>
      </header>
      <div className="min-h-0 flex-1 overflow-auto">{children}</div>
    </section>
  )
}

const tone = (score: number) => (score >= 0 ? 'var(--up)' : 'var(--down)')

type Prices = Record<string, PriceSummary>
type Quote = Extract<PriceSummary, { last: number }>
const quote = (p: Prices, sym: string): Quote | null => {
  const q = p[sym]
  return q && !q.error ? (q as Quote) : null
}
const fmtPct = (v: number | null | undefined) =>
  v == null ? '–' : `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(2)}%`
const pctColor = (v: number | null | undefined) =>
  v == null || v === 0 ? 'text-slate-400' : v > 0 ? 'text-[var(--up)]' : 'text-[var(--down)]'
const fmtPx = (v: number) => v.toLocaleString('en-IN', { maximumFractionDigits: 2 })

// ---------------------------------------------------------------- graph layout

type GNode = { row: ImpactRow; x: number; y: number; r: number; side: 1 | -1 }
type GEdge = { key: string; x1: number; y1: number; x2: number; y2: number; row: ImpactRow; dashed: boolean }

/** Rises fan out on the right, falls on the left; direct links on the inner arc. */
function layoutGraph(rows: ImpactRow[], alternateRings: boolean): { nodes: GNode[]; edges: GEdge[] } {
  const top = [...rows].sort((a, b) => Math.abs(b.score) - Math.abs(a.score)).slice(0, MAX_NODES)
  const nodes: GNode[] = []
  const hasUp = top.some((r) => r.direction === 'up')
  const hasDown = top.some((r) => r.direction === 'down')
  const oneSided = !(hasUp && hasDown)
  for (const side of [1, -1] as const) {
    const half = top
      .filter((r) => (side === 1 ? r.direction === 'up' : r.direction === 'down'))
      .sort((a, b) => a.sector.localeCompare(b.sector) || Math.abs(b.score) - Math.abs(a.score))
    const ringOf = (r: ImpactRow, i: number) => (alternateRings ? (i % 2 === 0 ? 1 : 2) : r.hops <= 1 ? 1 : 2)
    const rings: Record<1 | 2, ImpactRow[]> = { 1: [], 2: [] }
    half.forEach((r, i) => rings[ringOf(r, i) as 1 | 2].push(r))
    // one ring only -> push it outward; one side only -> fan wider so the space is used
    const single = rings[1].length === 0 || rings[2].length === 0
    for (const ring of [1, 2] as const) {
      const items = rings[ring]
      const outer = ring === 2 || single
      const rx = outer ? 320 : oneSided ? 235 : 175
      const ry = outer ? 225 : oneSided ? 195 : 140
      const spread = oneSided ? 78 : outer ? 74 : 62
      items.forEach((row, i) => {
        const t = items.length === 1 ? 0.5 : i / (items.length - 1)
        const a = ((-spread + 2 * spread * t) * Math.PI) / 180
        nodes.push({
          row,
          x: CX + side * rx * Math.cos(a),
          y: CY + ry * Math.sin(a),
          r: 4 + Math.min(1, Math.abs(row.score)) * 8,
          side,
        })
      })
    }
  }
  const bySym = new Map(nodes.map((n) => [n.row.symbol, n]))
  const edges: GEdge[] = nodes.map((n) => {
    const parts = n.row.via.split(' → ')
    const parent = parts.length > 2 ? bySym.get(parts[parts.length - 2]) : undefined
    return {
      key: n.row.symbol,
      x1: parent ? parent.x : CX,
      y1: parent ? parent.y : CY,
      x2: n.x,
      y2: n.y,
      row: n.row,
      dashed: n.row.why.startsWith('sector:'),
    }
  })
  return { nodes, edges }
}

function NetworkGraph({
  centerLabel,
  rows,
  prices,
  alternateRings,
  selected,
  onSelect,
  onOpen,
}: {
  centerLabel: string
  rows: ImpactRow[]
  prices: Prices
  alternateRings: boolean
  selected: string | null
  onSelect: (s: string) => void
  onOpen: (s: string) => void
}) {
  const { nodes, edges } = useMemo(() => layoutGraph(rows, alternateRings), [rows, alternateRings])
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="h-full w-full" role="img" aria-label={`Connections of ${centerLabel}`}>
      {[130, 175, 232, 335].map((r, i) => (
        <ellipse
          key={r}
          cx={CX}
          cy={CY}
          rx={i % 2 === 0 ? r * 0.55 + 20 : r}
          ry={i % 2 === 0 ? r * 0.55 : r * 0.7}
          fill="none"
          stroke="var(--hair-soft)"
          strokeWidth="1"
          strokeDasharray="2 5"
          opacity={i < 2 ? 0 : 0.8}
        />
      ))}
      {edges.map((e) => (
        <line
          key={e.key}
          x1={e.x1}
          y1={e.y1}
          x2={e.x2}
          y2={e.y2}
          stroke={tone(e.row.score)}
          strokeWidth={0.6 + Math.min(1, Math.abs(e.row.score)) * 2.4}
          strokeDasharray={e.dashed ? '4 4' : undefined}
          opacity={selected && selected !== e.key ? 0.18 : 0.6}
        />
      ))}
      {nodes.map((n) => {
        const on = selected === n.row.symbol
        return (
          <g
            key={n.row.symbol}
            className="cursor-pointer"
            onClick={() => onSelect(n.row.symbol)}
            onDoubleClick={() => onOpen(n.row.symbol)}
          >
            <circle cx={n.x} cy={n.y} r={n.r + 8} fill="transparent" />
            <circle
              cx={n.x}
              cy={n.y}
              r={n.r}
              fill={tone(n.row.score)}
              fillOpacity={0.28}
              stroke={on ? 'var(--acc)' : tone(n.row.score)}
              strokeWidth={on ? 2.5 : 1.25}
            />
            <text
              x={n.x + n.side * (n.r + 5)}
              y={n.y + 3.5}
              textAnchor={n.side === 1 ? 'start' : 'end'}
              fontSize="10"
              fill={on ? 'var(--acc)' : undefined}
              className={cn('select-none font-mono', !on && 'fill-slate-300')}
              fontWeight={on ? 700 : 500}
            >
              {n.row.symbol}
              {quote(prices, n.row.symbol)?.chg_1d != null ? (
                <tspan
                  dx="4"
                  fontWeight={500}
                  fill={(quote(prices, n.row.symbol)?.chg_1d ?? 0) >= 0 ? 'var(--up)' : 'var(--down)'}
                >
                  {fmtPct(quote(prices, n.row.symbol)?.chg_1d)}
                </tspan>
              ) : null}
            </text>
          </g>
        )
      })}
      <g>
        <rect x={CX - 62} y={CY - 17} width="124" height="34" fill="var(--acc)" />
        <text
          x={CX}
          y={CY + 4}
          textAnchor="middle"
          className="font-mono"
          fontSize="12"
          fontWeight="700"
          fill="var(--acc-ink)"
        >
          {centerLabel.length > 17 ? `${centerLabel.slice(0, 16)}…` : centerLabel}
        </text>
      </g>
      <text x="14" y="22" className="font-mono" fontSize="10" fill="var(--down)" letterSpacing="1.5">
        ◀ FALLS / LOSES OUT
      </text>
      <text x={W - 14} y="22" textAnchor="end" className="font-mono" fontSize="10" fill="var(--up)" letterSpacing="1.5">
        RISES WITH IT ▶
      </text>
      <text x="14" y={H - 10} className="fill-slate-500 font-mono" fontSize="9">
        click = inspect · double-click = re-centre · line weight = link strength · dashed = sector-level link
      </text>
    </svg>
  )
}

// ---------------------------------------------------------------- panels

const CHECK_COLOR: Record<LinkCheck['verdict'], string> = {
  CONFIRMED: 'text-[var(--up)]',
  MODERATE: 'text-[var(--warn)]',
  NOT_SUPPORTED: 'text-slate-500',
  CONTRADICTED: 'text-[var(--down)]',
  INSUFFICIENT: 'text-slate-600',
}

function CheckTag({ c }: { c?: LinkCheck }) {
  if (!c) return <span className="text-slate-700">·</span>
  return (
    <span className={cn('font-mono text-[9px] uppercase tabular-nums', CHECK_COLOR[c.verdict])} title={`${c.n} obs`}>
      {c.verdict === 'NOT_SUPPORTED' ? 'no ev.' : c.verdict.slice(0, 4)}
    </span>
  )
}

function Movers({
  title,
  rows,
  prices,
  selected,
  onSelect,
  onOpen,
}: {
  title: string
  rows: ImpactRow[]
  prices: Prices
  selected: string | null
  onSelect: (s: string) => void
  onOpen: (s: string) => void
}) {
  return (
    <div>
      <p className="sticky top-0 z-10 border-b border-[var(--hair-soft)] bg-[var(--panel)] px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.1em] text-slate-500">
        {title} <span className="text-slate-600">· {rows.length}</span>
      </p>
      {rows.length === 0 ? <p className="px-2.5 py-2 text-[11px] text-slate-600">none</p> : null}
      {rows.map((r) => (
        <button
          key={r.symbol}
          type="button"
          onClick={() => onSelect(r.symbol)}
          onDoubleClick={() => onOpen(r.symbol)}
          className={cn(
            'grid w-full grid-cols-[5.2rem_1fr_3rem_3.6rem_2rem] items-center gap-2 border-b border-[var(--hair-soft)] px-2.5 py-[3px] text-left',
            'hover:bg-white/[0.04] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--acc)]',
            selected === r.symbol && 'bg-[var(--acc-soft)]',
          )}
        >
          <span className="truncate font-mono text-[12px] font-semibold text-slate-100">{r.symbol}</span>
          <span className="flex items-center gap-1.5">
            <span className="h-[5px] flex-1 bg-white/[0.05]">
              <span
                className="block h-full"
                style={{ width: `${Math.min(100, Math.abs(r.score) * 100)}%`, background: tone(r.score) }}
              />
            </span>
          </span>
          <span className="text-right font-mono text-[11px] tabular-nums" style={{ color: tone(r.score) }}>
            {r.score > 0 ? '+' : '−'}
            {Math.abs(r.score).toFixed(2)}
          </span>
          <span
            className={cn('text-right font-mono text-[11px] tabular-nums', pctColor(quote(prices, r.symbol)?.chg_1d))}
            title="1-day change"
          >
            {fmtPct(quote(prices, r.symbol)?.chg_1d)}
          </span>
          <CheckTag c={r.check} />
        </button>
      ))}
    </div>
  )
}

function SectorHeat({ rows }: { rows: ImpactRow[] }) {
  const tiles = useMemo(() => {
    const m = new Map<string, number[]>()
    rows.forEach((r) => m.set(r.sector, [...(m.get(r.sector) ?? []), r.score]))
    return [...m.entries()]
      .map(([sector, v]) => ({ sector, score: v.reduce((a, b) => a + b, 0) / v.length, n: v.length }))
      .sort((a, b) => Math.abs(b.score) - Math.abs(a.score))
  }, [rows])
  if (tiles.length === 0) return <p className="p-2.5 text-[11px] text-slate-600">no sector spill-over</p>
  return (
    <div className="grid grid-cols-2 gap-px bg-[var(--hair)] p-px sm:grid-cols-3">
      {tiles.map((t) => (
        <div
          key={t.sector}
          className="bg-[var(--panel)] px-2 py-1.5"
          style={{
            backgroundImage: `linear-gradient(${tone(t.score)}, ${tone(t.score)})`,
            backgroundBlendMode: 'normal',
            // heat = |avg score|; the gradient is faded by overlaying the panel colour
            boxShadow: `inset 0 0 0 100px color-mix(in srgb, var(--panel) ${Math.round(
              100 - Math.min(0.6, Math.abs(t.score) * 0.9) * 100,
            )}%, transparent)`,
          }}
        >
          <p className="truncate text-[11px] font-semibold text-slate-100">{t.sector}</p>
          <p className="font-mono text-[11px] tabular-nums" style={{ color: tone(t.score) }}>
            {t.score > 0 ? '+' : '−'}
            {Math.abs(t.score).toFixed(2)} <span className="text-slate-500">· {t.n}</span>
          </p>
        </div>
      ))}
    </div>
  )
}

function Evidence({ row, prices, onOpen }: { row: ImpactRow | null; prices: Prices; onOpen: (s: string) => void }) {
  if (!row) return <p className="p-2.5 text-[11px] text-slate-600">Select a node or a row to see why it is linked.</p>
  const c = row.check
  const q = quote(prices, row.symbol)
  const kv = (k: string, v: React.ReactNode) => (
    <div className="flex justify-between gap-3 border-b border-[var(--hair-soft)] py-[3px]">
      <dt className="font-mono text-[10px] uppercase tracking-wider text-slate-500">{k}</dt>
      <dd className="text-right font-mono text-[11.5px] tabular-nums text-slate-200">{v}</dd>
    </div>
  )
  return (
    <div className="p-2.5">
      <div className="flex items-baseline justify-between gap-2">
        <p className="font-mono text-sm font-bold text-[var(--acc)]">{row.symbol}</p>
        <button
          type="button"
          onClick={() => onOpen(row.symbol)}
          className="border border-[var(--hair)] px-1.5 py-0.5 font-mono text-[10px] uppercase text-slate-300 hover:border-[var(--acc)] hover:text-[var(--acc)]"
        >
          centre on {row.symbol} ↵
        </button>
      </div>
      <p className="mb-1 text-[11px] text-slate-400">
        {row.name} · {row.sector}
      </p>
      <dl>
        {kv(
          'Effect',
          <span style={{ color: tone(row.score) }}>
            {row.direction === 'up' ? '▲ rises' : '▼ falls'} · {row.strength} ({Math.abs(row.score).toFixed(2)})
          </span>,
        )}
        {kv('Path', <span className="text-[10.5px]">{row.via}</span>)}
        {kv('Paths found', row.paths)}
        {kv(
          'Last price',
          q ? (
            <span className="flex items-center gap-2">
              <Sparkline points={q.series} width={56} height={14} />
              ₹{fmtPx(q.last)}
            </span>
          ) : (
            <span className="text-slate-600">–</span>
          ),
        )}
        {q ? kv('1d / 5d / 1m', <span className="flex gap-2">
          <span className={pctColor(q.chg_1d)}>{fmtPct(q.chg_1d)}</span>
          <span className={pctColor(q.chg_5d)}>{fmtPct(q.chg_5d)}</span>
          <span className={pctColor(q.chg_1m)}>{fmtPct(q.chg_1m)}</span>
        </span>) : null}
        {kv(
          'Price check',
          c ? (
            <span className={CHECK_COLOR[c.verdict]}>{c.verdict.replace('_', ' ').toLowerCase()}</span>
          ) : (
            <span className="text-slate-600">not tested</span>
          ),
        )}
        {c && c.verdict !== 'INSUFFICIENT'
          ? kv('Corr / t / n', `${c.corr ?? '–'} / ${c.t ?? '–'} / ${c.n}`)
          : null}
        {c?.hit_when_src_up != null ? kv('Hit rate (src up)', `${Math.round(c.hit_when_src_up * 100)}%`) : null}
      </dl>
      <p className="mt-1.5 text-[11.5px] leading-snug text-slate-300">{row.why}</p>
    </div>
  )
}


// ---------------------------------------------------------------- outlook

const LEAN_COLOR: Record<string, string> = {
  'lean positive': 'var(--up)',
  'lean negative': 'var(--down)',
  neutral: '#a1a1aa',
  'no signals': '#52525b',
}
const KIND_LABEL: Record<string, string> = {
  own: 'own news',
  result: 'results',
  partner: 'partners',
  sector: 'sector',
  driver: 'macro',
}

function LeanBadge({ label, lean }: { label: string; lean: number }) {
  return (
    <span className="flex items-baseline gap-2 font-mono">
      <span className="text-[13px] font-bold uppercase" style={{ color: LEAN_COLOR[label] }}>
        {label === 'lean positive' ? '▲ ' : label === 'lean negative' ? '▼ ' : ''}
        {label}
      </span>
      {label !== 'no signals' ? (
        <span className="text-[11px] tabular-nums text-slate-500">
          {lean > 0 ? '+' : lean < 0 ? '−' : ''}
          {Math.abs(lean).toFixed(2)}
        </span>
      ) : null}
    </span>
  )
}

function HeartbeatStrip({ health }: { health: OutlookHealth | undefined }) {
  const beat = useRunHeartbeat()
  const age = health?.age_sec
  const ageText =
    age == null ? 'never run' : age < 90 ? 'just now' : age < 5400 ? `${Math.round(age / 60)}m ago` : `${Math.round(age / 3600)}h ago`
  const dot =
    !health || health.status === 'never_run' ? '#52525b' : health.status === 'stale' ? 'var(--warn)' : 'var(--up)'
  return (
    <span className="flex items-center gap-2 normal-case">
      <span className="inline-block size-1.5 rounded-full" style={{ background: dot }} />
      <span title={health ? Object.entries(health.sources).map(([k, v]) => `${k}: ${v}`).join('\n') : ''}>
        heartbeat {ageText} · {health?.sources_ok ?? 0}/{health?.sources_total ?? 0} feeds · brain {health?.brain ?? '–'}
      </span>
      <button
        type="button"
        onClick={() => beat.mutate()}
        disabled={beat.isPending}
        className="border border-[var(--hair)] px-1.5 py-0.5 uppercase text-slate-300 enabled:hover:border-[var(--acc)] enabled:hover:text-[var(--acc)] disabled:opacity-50"
      >
        {beat.isPending ? 'running…' : 'run heartbeat'}
      </button>
    </span>
  )
}

function OutlookBody({
  stock,
  sector,
  health,
  onOpen,
}: {
  stock: StockOutlook | undefined
  sector: SectorOutlook | undefined
  health: OutlookHealth | undefined
  onOpen: (s: string) => void
}) {
  const none = (health?.counts.signals ?? 0) === 0
  if (none) {
    return (
      <div className="p-3 text-[12px] leading-relaxed text-slate-400">
        <p className="font-semibold text-slate-200">No signals yet — the body is built but hasn't been fed.</p>
        <p className="mt-1">
          Press <span className="font-mono text-[var(--acc)]">run heartbeat</span> (needs internet) to pull headlines.
          With no API key it reads them with keyword rules; set <span className="font-mono">GEMINI_API_KEY</span> or{' '}
          <span className="font-mono">ANTHROPIC_API_KEY</span> for the LLM brain, and{' '}
          <span className="font-mono">OUTLOOK_WATCH=MARUTI,TCS,…</span> to also read quarterly results.
        </p>
      </div>
    )
  }
  if (sector) {
    return (
      <div className="p-2.5">
        <div className="mb-1.5 flex items-baseline justify-between">
          <LeanBadge label={sector.label} lean={sector.lean} />
          <span className="font-mono text-[10px] text-slate-500">
            {sector.covered}/{sector.members} stocks have signals
          </span>
        </div>
        {sector.stocks.map((r) => (
          <button
            key={r.symbol}
            type="button"
            onClick={() => onOpen(r.symbol)}
            className="grid w-full grid-cols-[6rem_1fr_4rem] items-center gap-2 border-b border-[var(--hair-soft)] py-[3px] text-left hover:bg-white/[0.04]"
          >
            <span className="font-mono text-[12px] font-semibold text-slate-100">{r.symbol}</span>
            <span className="truncate text-[11px] text-slate-500">{r.name}</span>
            <span className="text-right font-mono text-[11px] tabular-nums" style={{ color: LEAN_COLOR[r.label] }}>
              {r.lean > 0 ? '+' : r.lean < 0 ? '−' : ''}
              {Math.abs(r.lean).toFixed(2)}
            </span>
          </button>
        ))}
      </div>
    )
  }
  if (!stock) return <p className="p-3 text-[11px] text-slate-600">Loading…</p>
  return (
    <div className="p-2.5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <LeanBadge label={stock.label} lean={stock.lean} />
        <span className="font-mono text-[10px] uppercase text-slate-500">confidence {stock.confidence}</span>
      </div>
      {Object.keys(stock.by_kind).length ? (
        <p className="mt-1 flex flex-wrap gap-x-3 font-mono text-[10.5px] tabular-nums text-slate-500">
          {Object.entries(stock.by_kind).map(([k, v]) => (
            <span key={k}>
              {KIND_LABEL[k] ?? k}{' '}
              <span style={{ color: v >= 0 ? 'var(--up)' : 'var(--down)' }}>
                {v > 0 ? '+' : v < 0 ? '−' : ''}
                {Math.abs(v).toFixed(2)}
              </span>
            </span>
          ))}
        </p>
      ) : null}
      {stock.result ? (
        <p className="mt-1.5 border border-[var(--hair-soft)] px-2 py-1 text-[11.5px] text-slate-300">
          <span className="font-mono text-[10px] uppercase text-slate-500">last quarter ({stock.result.period}) </span>
          <span className="font-semibold" style={{ color: stock.result.score >= 0.25 ? 'var(--up)' : stock.result.score <= -0.25 ? 'var(--down)' : undefined }}>
            {stock.result.label}
          </span>
          {stock.result.payload.reasons?.length ? ` — ${stock.result.payload.reasons.join('; ')}` : ''}
        </p>
      ) : null}
      <ul className="mt-1.5">
        {stock.reasons.map((r, i) => (
          <li key={i} className="border-b border-[var(--hair-soft)] py-1.5">
            <div className="flex items-baseline gap-2">
              <span
                className="w-12 shrink-0 font-mono text-[10px] uppercase"
                style={{ color: r.value >= 0 ? 'var(--up)' : 'var(--down)' }}
              >
                {KIND_LABEL[r.kind] ?? r.kind}
              </span>
              <span className="min-w-0 text-[12px] text-slate-200">
                {r.url ? (
                  <a href={r.url} target="_blank" rel="noreferrer noopener" className="hover:text-[var(--acc)] hover:underline">
                    {r.title ?? r.reason}
                  </a>
                ) : (
                  (r.title ?? r.reason)
                )}
              </span>
              <span className="ml-auto shrink-0 font-mono text-[10.5px] tabular-nums text-slate-500">
                {r.value > 0 ? '+' : r.value < 0 ? '−' : ''}
                {Math.abs(r.value).toFixed(2)}
              </span>
            </div>
            {r.via ? <p className="pl-14 font-mono text-[10px] text-slate-600">via {r.via}</p> : null}
          </li>
        ))}
        {stock.reasons.length === 0 ? (
          <li className="py-2 text-[11.5px] text-slate-500">
            Nothing in the last 14 days touches this stock, its partners, its sector or its macro drivers.
          </li>
        ) : null}
      </ul>
    </div>
  )
}

// ---------------------------------------------------------------- page

export function TerminalPage() {
  const meta = useLinkMapMeta()
  const [target, setTarget] = useState<Target>({ kind: 'company', id: 'MARUTI' })
  const [history, setHistory] = useState<Target[]>([])
  const [hops, setHops] = useState(2)
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const [selected, setSelected] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)

  const company = useCompanyImpact(target.kind === 'company' ? target.id : '', hops)
  const sector = useSectorImpact(target.kind === 'sector' ? target.id : '', hops)
  const driver = useDriverImpact(target.kind === 'driver' ? target.id : '')
  const active = target.kind === 'company' ? company : target.kind === 'sector' ? sector : driver
  const rows: ImpactRow[] = useMemo(() => active.data?.impact ?? [], [active.data])

  const go = (t: Target) => {
    setHistory((h) => [...h.slice(-19), target])
    setTarget(t)
    setSelected(null)
    setQuery('')
    setOpen(false)
  }
  const back = () => {
    const prev = history[history.length - 1]
    if (!prev) return
    setHistory((h) => h.slice(0, -1))
    setTarget(prev)
    setSelected(null)
  }

  const m = meta.data
  const matches = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q || !m) return [] as { t: Target; label: string; sub: string }[]
    const out: { t: Target; label: string; sub: string }[] = []
    m.stocks.forEach((s) => {
      if (s.symbol.toLowerCase().includes(q) || s.name.toLowerCase().includes(q))
        out.push({ t: { kind: 'company', id: s.symbol }, label: s.symbol, sub: s.name })
    })
    m.sectors.forEach((s) => {
      if (s.name.toLowerCase().includes(q)) out.push({ t: { kind: 'sector', id: s.name }, label: s.name, sub: `${s.stocks} stocks` })
    })
    m.drivers.forEach((d) => {
      if (d.label.toLowerCase().includes(q) || d.id.includes(q))
        out.push({ t: { kind: 'driver', id: d.id }, label: d.label, sub: d.id })
    })
    const rank = (x: { label: string }) => (x.label.toLowerCase() === q ? 0 : x.label.toLowerCase().startsWith(q) ? 1 : 2)
    return out.sort((a, b) => rank(a) - rank(b)).slice(0, 9)
  }, [query, m])

  // "/" focuses the command line, Backspace-on-empty is left alone; Esc closes the list.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === '/' && document.activeElement?.tagName !== 'INPUT' && document.activeElement?.tagName !== 'SELECT') {
        e.preventDefault()
        input.current?.focus()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const centerLabel =
    target.kind === 'company'
      ? target.id
      : target.kind === 'sector'
        ? target.id
        : (driver.data?.label ?? target.id)
  const subtitle =
    target.kind === 'company' && company.data
      ? `${company.data.name} · ${company.data.sector}`
      : target.kind === 'sector' && sector.data
        ? `${sector.data.members.length} members · if the sector rallies`
        : target.kind === 'driver' && driver.data
          ? driver.data.note
          : ''
  const ups = rows.filter((r) => r.direction === 'up')
  const downs = rows.filter((r) => r.direction === 'down')
  const sel = rows.find((r) => r.symbol === selected) ?? null

  // Real prices for the centre stock and the strongest links (the server caps a request at 40,
  // three of which are the index tape).
  const priceSymbols = useMemo(() => {
    const top = [...rows].sort((a, b) => Math.abs(b.score) - Math.abs(a.score)).slice(0, 36).map((r) => r.symbol)
    return target.kind === 'company' ? [target.id, ...top] : top
  }, [rows, target])
  const health = useOutlookHealth()
  const stockOutlook = useStockOutlook(target.kind === 'company' ? target.id : '')
  const sectorOutlook = useSectorOutlook(target.kind === 'sector' ? target.id : '')
  const priceQ = usePrices(priceSymbols)
  const prices: Prices = priceQ.data?.prices ?? {}
  const centerQuote = target.kind === 'company' ? quote(prices, target.id) : null
  const openStock = (s: string) => go({ kind: 'company', id: s })

  return (
    <div className="-mx-1 flex flex-col gap-1.5 font-sans">
      {/* command line */}
      <div className="relative flex flex-wrap items-center gap-2 border border-[var(--acc)]/60 bg-black px-2.5 py-1.5">
        <span className="font-mono text-[11px] font-bold text-[var(--acc)]">&gt;</span>
        <input
          ref={input}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value)
            setOpen(true)
          }}
          onFocus={() => setOpen(true)}
          onBlur={() => setTimeout(() => setOpen(false), 120)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && matches[0]) go(matches[0].t)
            if (e.key === 'Escape') setOpen(false)
          }}
          placeholder="Type a stock, sector or driver — MARUTI, Real Estate, crude…   ( / to focus )"
          aria-label="Command line"
          className="min-w-[16rem] flex-1 bg-transparent font-mono text-[13px] text-slate-100 placeholder:text-slate-600 focus:outline-none"
        />
        <button
          type="button"
          onClick={back}
          disabled={history.length === 0}
          className="border border-[var(--hair)] px-2 py-0.5 font-mono text-[10px] uppercase text-slate-300 enabled:hover:border-[var(--acc)] disabled:opacity-30"
        >
          ◀ back
        </button>
        {target.kind !== 'driver' ? (
          <label className="flex items-center gap-1.5 font-mono text-[10px] uppercase text-slate-500">
            reach
            <select
              value={hops}
              onChange={(e) => setHops(Number(e.target.value))}
              aria-label="Reach"
              className="border border-[var(--hair)] bg-black px-1 py-0.5 text-slate-200"
            >
              <option value={1}>1 step</option>
              <option value={2}>2 steps</option>
              <option value={3}>3 steps</option>
            </select>
          </label>
        ) : null}
        {open && matches.length > 0 ? (
          <ul className="absolute left-0 right-0 top-full z-20 border border-[var(--acc)]/60 bg-black shadow-xl">
            {matches.map((x, i) => (
              <li key={`${x.t.kind}:${x.t.id}`}>
                <button
                  type="button"
                  onMouseDown={(e) => {
                    e.preventDefault()
                    go(x.t)
                  }}
                  className={cn(
                    'flex w-full items-center gap-3 px-2.5 py-1 text-left hover:bg-[var(--acc-soft)]',
                    i === 0 && 'bg-white/[0.04]',
                  )}
                >
                  <span className="w-14 font-mono text-[10px] text-[var(--acc)]">{KIND_TAG[x.t.kind]}</span>
                  <span className="font-mono text-[12.5px] font-semibold text-slate-100">{x.label}</span>
                  <span className="truncate text-[11px] text-slate-500">{x.sub}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : null}
      </div>

      {/* index tape */}
      <div className="flex flex-wrap items-center gap-x-5 gap-y-0.5 border border-[var(--hair)] bg-black px-2.5 py-1 font-mono text-[11px] tabular-nums">
        {['NIFTY', 'BANKNIFTY', 'SENSEX'].map((k) => {
          const q = quote(prices, k)
          return (
            <span key={k} className="flex items-baseline gap-2">
              <span className="text-slate-500">{k}</span>
              {q ? (
                <>
                  <span className="text-slate-100">{fmtPx(q.last)}</span>
                  <span className={pctColor(q.chg_1d)}>{fmtPct(q.chg_1d)}</span>
                </>
              ) : (
                <span className="text-slate-700">–</span>
              )}
            </span>
          )
        })}
        <span className="ml-auto text-[10px] text-slate-600">
          {priceQ.data && !priceQ.data.available
            ? priceQ.data.reason
            : priceQ.data?.pending.length
              ? `loading ${priceQ.data.pending.length} prices…`
              : centerQuote
                ? `daily close · as of ${centerQuote.as_of}`
                : 'daily closes · Dhan'}
        </span>
      </div>

      {/* security header */}
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-0.5 border border-[var(--hair)] bg-[var(--panel)] px-2.5 py-1.5">
        <span className="font-mono text-[10px] font-bold text-[var(--acc)]">{KIND_TAG[target.kind]}</span>
        <span className="font-mono text-lg font-extrabold leading-none text-slate-50">{centerLabel}</span>
        {centerQuote ? (
          <span className="flex items-baseline gap-3 font-mono tabular-nums">
            <span className="text-lg font-bold text-slate-50">₹{fmtPx(centerQuote.last)}</span>
            <span className={cn('text-[13px] font-semibold', pctColor(centerQuote.chg_1d))}>
              {fmtPct(centerQuote.chg_1d)}
            </span>
            <span className="text-[11px] text-slate-500">
              5d <span className={pctColor(centerQuote.chg_5d)}>{fmtPct(centerQuote.chg_5d)}</span> · 1m{' '}
              <span className={pctColor(centerQuote.chg_1m)}>{fmtPct(centerQuote.chg_1m)}</span>
            </span>
            <Sparkline points={centerQuote.series} width={110} height={22} />
          </span>
        ) : null}
        <span className="text-[12px] text-slate-400">{subtitle}</span>
        <span className="ml-auto font-mono text-[11px] tabular-nums text-slate-500">
          <span className="text-[var(--up)]">▲ {ups.length}</span> · <span className="text-[var(--down)]">▼ {downs.length}</span>
          {active.isFetching ? ' · …' : ''}
        </span>
      </div>
      {active.error ? (
        <p className="border border-[var(--armed)]/40 bg-[var(--armed)]/10 px-2.5 py-1 text-xs text-[var(--armed)]">
          {active.error instanceof Error ? active.error.message : 'Failed to load'}
        </p>
      ) : null}

      <div className="grid gap-1.5 xl:grid-cols-[minmax(0,1fr)_23rem]">
        <Panel tag="GRAPH" title="Connection network" right={`${Math.min(rows.length, MAX_NODES)} of ${rows.length} shown`} className="h-[34rem]">
          <NetworkGraph
            centerLabel={centerLabel}
            rows={rows}
            prices={prices}
            alternateRings={target.kind === 'driver'}
            selected={selected}
            onSelect={setSelected}
            onOpen={openStock}
          />
        </Panel>
        <Panel tag="MOVERS" title="Likely direction" right="score · 1d · check" className="h-[34rem]">
          <Movers title="Rises with it" rows={ups} prices={prices} selected={selected} onSelect={setSelected} onOpen={openStock} />
          <Movers title="Falls / loses out" rows={downs} prices={prices} selected={selected} onSelect={setSelected} onOpen={openStock} />
        </Panel>
      </div>

      <Panel
        tag="OUTLOOK"
        title={target.kind === 'sector' ? 'News & results lean — sector' : 'News & results lean'}
        right={<HeartbeatStrip health={health.data} />}
        className="max-h-[26rem]"
      >
        {target.kind === 'driver' ? (
          <p className="p-3 text-[11.5px] text-slate-500">Pick a stock or a sector to see its news-and-results lean.</p>
        ) : (
          <OutlookBody
            stock={target.kind === 'company' ? stockOutlook.data : undefined}
            sector={target.kind === 'sector' ? sectorOutlook.data : undefined}
            health={health.data}
            onOpen={openStock}
          />
        )}
      </Panel>

      <div className="grid gap-1.5 lg:grid-cols-3">
        <Panel tag="SECT" title="Sector spill-over" className="h-72">
          <SectorHeat rows={rows} />
        </Panel>
        <Panel tag="DRV" title={target.kind === 'company' ? 'What moves this stock' : 'Context'} className="h-72">
          {target.kind === 'company' && company.data ? (
            company.data.drivers.length === 0 ? (
              <p className="p-2.5 text-[11px] text-slate-600">No macro driver mapped to this stock yet.</p>
            ) : (
              company.data.drivers.map((d) => (
                <button
                  key={d.driver}
                  type="button"
                  onClick={() => go({ kind: 'driver', id: d.driver })}
                  className="block w-full border-b border-[var(--hair-soft)] px-2.5 py-1.5 text-left hover:bg-white/[0.04]"
                >
                  <span className="flex items-baseline justify-between gap-2">
                    <span className="text-[12px] font-semibold text-slate-100">{d.label}</span>
                    <span className="font-mono text-[11px] tabular-nums" style={{ color: tone(d.sign) }}>
                      {d.sign > 0 ? '▲' : '▼'} {'●'.repeat(d.strength)}
                    </span>
                  </span>
                  <span className="text-[11px] text-slate-500">{d.note}</span>
                </button>
              ))
            )
          ) : (
            <p className="p-2.5 text-[11.5px] leading-snug text-slate-400">
              {target.kind === 'sector' && sector.data
                ? `Members: ${sector.data.members.map((x) => x.symbol).join(', ')}`
                : subtitle}
            </p>
          )}
        </Panel>
        <Panel tag="WHY" title="Evidence" className="h-72">
          <Evidence row={sel} prices={prices} onOpen={openStock} />
        </Panel>
      </div>

      <p className="flex flex-wrap gap-x-4 border border-[var(--hair)] bg-black px-2.5 py-1 font-mono text-[10px] text-slate-500">
        <span>{m ? `${m.counts.stocks} stocks · ${m.counts.links} links · ${m.counts.driver_effects} driver effects` : 'loading map…'}</span>
        <span className={m?.validation ? 'text-[var(--up)]' : 'text-[var(--warn)]'}>
          {m?.validation
            ? `price check ${istTodayDate(new Date(m.validation.generated))} · ${m.validation.links_checked + m.validation.effects_checked} tested`
            : 'seed links unverified — run scripts.linkmap_validate'}
        </span>
        <span className="ml-auto">scores are relative link strength, not forecasts</span>
      </p>
    </div>
  )
}
