import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { api } from '../lib/api'
import { usePollMs } from '../hooks/usePageVisible'
import { Button } from './ui/Button'
import { StatTile } from './ui/StatTile'

type BrainStatus = {
  enabled?: boolean
  trained_at_ist?: string | null
  rows?: number
  live_rows?: number
  seeded_with_backtest?: boolean
  gate_armed?: boolean
  min_win_prob_gate?: number
  oos_delta_rupees?: number | null
  oos_static_rupees?: number | null
  oos_gated_rupees?: number | null
  kept_fraction?: number | null
  top_features?: [string, number][]
  model_present?: boolean
}

type BrainTrade = {
  created_at: string
  instrument: string
  action: string
  status: string
  pnl: number | null
  verdict: 'TAKE' | 'SKIP'
  score: number
  reasons: string[]
}
type BrainTrades = {
  enforcing: string[]
  report: Record<'TAKE' | 'SKIP', { trades: number; wins: number; net: number }> & {
    note: string
    by_chronos?: Record<'agree' | 'disagree' | 'flat', { trades: number; wins: number; net: number }>
  }
  crypto_report?: Record<'TAKE' | 'SKIP', { trades: number; wins: number; net: number }>
  rows: BrainTrade[]
}

type ShadowMult = { mult: number; trades: number; real_gross: number; shadow_gross: number; diff: number }
type SellShadow = {
  enabled: boolean
  open: number
  note: string
  mults: Record<string, ShadowMult>
}

type Commentary = {
  text?: string
  source?: string
  generated_at_ist?: string
}

const rupees = (v?: number | null) =>
  v == null ? '—' : `${v < 0 ? '-' : ''}₹${Math.abs(Math.round(v)).toLocaleString('en-IN')}`

export function BrainPanel() {
  const qc = useQueryClient()
  const poll = usePollMs(60_000)

  const { data } = useQuery({
    queryKey: ['brain'],
    queryFn: () => api<BrainStatus>('/api/brain/status'),
    refetchInterval: poll,
  })

  const commentary = useQuery({
    queryKey: ['brain-commentary'],
    queryFn: () => api<Commentary>('/api/brain/commentary?kind=pre_open'),
    refetchInterval: usePollMs(300_000),
  })

  const tradeBrain = useQuery({
    queryKey: ['brain-trades'],
    queryFn: () => api<BrainTrades>('/api/brain/trades'),
    refetchInterval: poll,
  })

  const shadow = useQuery({
    queryKey: ['sell-shadow'],
    queryFn: () => api<SellShadow>('/api/sell-shadow'),
    refetchInterval: poll,
  })

  const train = useMutation({
    mutationFn: () => api('/api/brain/train', { method: 'POST', body: JSON.stringify({}) }),
    onSuccess: (r: unknown) => {
      const res = r as { trained?: boolean; reason?: string; gate_armed?: boolean }
      if (res?.trained) toast.success(res.gate_armed ? 'Trained — gate armed' : 'Trained — gate stayed off')
      else toast.message(res?.reason ?? 'Not trained')
      void qc.invalidateQueries({ queryKey: ['brain'] })
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const refreshBrief = useMutation({
    mutationFn: () => api('/api/brain/commentary?kind=pre_open&refresh=true'),
    onSuccess: () => {
      toast.success('Brief refreshed')
      void qc.invalidateQueries({ queryKey: ['brain-commentary'] })
    },
    onError: (e: Error) => toast.error(e.message),
  })

  const armed = data?.gate_armed === true
  const delta = data?.oos_delta_rupees

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <span
          className={`rounded-full px-2.5 py-1 text-xs font-semibold ${
            armed ? 'bg-[var(--up)]/15 text-[var(--up)]' : 'bg-slate-700/50 text-slate-300'
          }`}
        >
          {armed ? `Gate armed @ ${((data?.min_win_prob_gate ?? 0) * 100).toFixed(0)}%` : 'Gate not armed'}
        </span>
        {data?.seeded_with_backtest ? (
          <span className="rounded-full bg-[var(--warn)]/15 px-2.5 py-1 text-xs text-[var(--warn)]">
            seeded with backtest rows
          </span>
        ) : null}
        <Button
          onClick={() => train.mutate()}
          pending={train.isPending}
        >
          {train.isPending ? 'Training…' : 'Retrain brain'}
        </Button>
        <Button
          onClick={() => refreshBrief.mutate()}
          pending={refreshBrief.isPending}
        >
          Refresh brief
        </Button>
      </div>

      {!armed ? (
        <p className="rounded-md border border-slate-800 bg-slate-900/40 p-3 text-sm text-slate-400">
          The gate arms only when testing on trades it hasn't seen before shows it beats trading
          every setup, measured in rupees. Right now it does not{delta != null ? ` (${rupees(delta)} on that held-back test)` : ''},
          so every setup passes and only the regime filter is active.
        </p>
      ) : null}

      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {[
          ['Training rows', `${data?.rows ?? 0} (${data?.live_rows ?? 0} live)`],
          ['Held-back test, gate off', rupees(data?.oos_static_rupees)],
          ['Held-back test, gate on', rupees(data?.oos_gated_rupees)],
          ['Gate edge', rupees(delta)],
          ['Trades kept', data?.kept_fraction != null ? `${(data.kept_fraction * 100).toFixed(0)}%` : '—'],
          ['Model file', data?.model_present ? 'Present' : 'Missing'],
          ['Last trained', data?.trained_at_ist ? data.trained_at_ist.slice(0, 16).replace('T', ' ') : '—'],
          ['Gate enabled', data?.enabled ? 'Yes' : 'No'],
        ].map(([label, val]) => (
          <StatTile key={String(label)} label={String(label)} value={String(val)} />
        ))}
      </div>

      {data?.top_features?.length ? (
        <div>
          <h4 className="mb-2 text-xs uppercase tracking-wide text-slate-500">
            Strongest signals (model weights)
          </h4>
          <div className="flex flex-wrap gap-2">
            {data.top_features.map(([name, w]) => (
              <span
                key={name}
                className={`rounded border px-2 py-1 font-mono text-xs ${
                  w >= 0
                    ? 'border-[var(--up)]/60 text-[var(--up)]'
                    : 'border-[var(--down)]/60 text-[var(--down)]'
                }`}
                title={w >= 0 ? 'higher value → more likely a win' : 'higher value → more likely a loss'}
              >
                {name} {w >= 0 ? '+' : ''}
                {w.toFixed(3)}
              </span>
            ))}
          </div>
        </div>
      ) : null}

      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <h4 className="text-xs uppercase tracking-wide text-slate-500">Trade brain</h4>
          <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
            {tradeBrain.data?.enforcing?.length ? `blocking SKIP trades on: ${tradeBrain.data.enforcing.join(', ')}` : 'shadow — records only, blocks nothing'}
          </span>
        </div>
        <p className="text-sm text-slate-400">{tradeBrain.data?.report?.note ?? 'No verdicts yet.'}</p>
        {tradeBrain.data ? (
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
            {(['TAKE', 'SKIP'] as const).flatMap((k) => [
              [`${k} trades`, `${tradeBrain.data.report[k].trades} (${tradeBrain.data.report[k].wins} won)`],
              [`${k} net`, rupees(tradeBrain.data.report[k].net)],
            ]).map(([label, val]) => (
              <StatTile key={label} label={label} value={val} />
            ))}
          </div>
        ) : null}
        {tradeBrain.data?.report?.by_chronos &&
        Object.values(tradeBrain.data.report.by_chronos).some((g) => g.trades > 0) ? (
          <p className="text-xs text-slate-500">
            Chronos forecast vs the trade's side (India):{' '}
            {(['agree', 'disagree', 'flat'] as const)
              .map((k) => {
                const g = tradeBrain.data!.report.by_chronos![k]
                return `${k} ${g.trades} trades (${g.wins} won, ${rupees(g.net)})`
              })
              .join(' · ')}
          </p>
        ) : null}
        {tradeBrain.data?.crypto_report &&
        tradeBrain.data.crypto_report.TAKE.trades + tradeBrain.data.crypto_report.SKIP.trades > 0 ? (
          <p className="text-xs text-slate-500">
            Crypto (USD): TAKE {tradeBrain.data.crypto_report.TAKE.trades} trades,{' '}
            {tradeBrain.data.crypto_report.TAKE.net >= 0 ? '+' : '-'}$
            {Math.abs(tradeBrain.data.crypto_report.TAKE.net).toFixed(2)} · SKIP{' '}
            {tradeBrain.data.crypto_report.SKIP.trades} trades,{' '}
            {tradeBrain.data.crypto_report.SKIP.net >= 0 ? '+' : '-'}$
            {Math.abs(tradeBrain.data.crypto_report.SKIP.net).toFixed(2)}
          </p>
        ) : null}
        {tradeBrain.data?.rows?.length ? (
          <div className="overflow-x-auto rounded-md border border-slate-800">
            <table className="min-w-full text-xs">
              <thead className="text-slate-500">
                <tr className="border-b border-slate-800 [&>th]:px-3 [&>th]:py-2 [&>th]:text-left [&>th]:font-medium">
                  <th>Time</th>
                  <th>Index</th>
                  <th>Trade</th>
                  <th>Brain</th>
                  <th>Why</th>
                  <th>Result</th>
                </tr>
              </thead>
              <tbody className="font-mono">
                {tradeBrain.data.rows.map((r, i) => (
                  <tr key={i} className="border-b border-slate-800/60 align-top text-slate-300 [&>td]:px-3 [&>td]:py-1.5">
                    <td className="tabular-nums text-slate-500">{r.created_at.slice(5, 16).replace('T', ' ')}</td>
                    <td>{r.instrument}</td>
                    <td>{r.action.replace(/_/g, ' ').toLowerCase()}</td>
                    <td className={r.verdict === 'TAKE' ? 'text-[var(--up)]' : 'text-[var(--down)]'}>
                      {r.verdict} ({r.score > 0 ? '+' : ''}
                      {r.score})
                    </td>
                    <td className="max-w-[28rem] font-sans text-slate-400">{r.reasons.join('; ')}</td>
                    <td
                      className={`tabular-nums ${
                        r.pnl == null ? 'text-slate-500' : r.pnl >= 0 ? 'text-[var(--up)]' : 'text-[var(--down)]'
                      }`}
                    >
                      {r.pnl == null ? r.status.toLowerCase() : rupees(r.pnl)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>

      {shadow.data ? (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <h4 className="text-xs uppercase tracking-wide text-slate-500">
              Wider sell stops — paper test
            </h4>
            <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
              {shadow.data.enabled ? 'running beside the real trades' : 'switched off'}
            </span>
          </div>
          <p className="text-sm text-slate-400">{shadow.data.note}</p>
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
            {Object.values(shadow.data.mults).map((m) => (
              <StatTile
                key={m.mult}
                label={`${m.mult >= 10 ? 'Hold to close' : `${m.mult}x stop`} vs real (${m.trades} trades)`}
                value={`${rupees(m.shadow_gross)} vs ${rupees(m.real_gross)}`}
              />
            ))}
            <StatTile label="Still open" value={String(shadow.data.open)} />
          </div>
        </div>
      ) : null}

      {commentary.data?.text ? (
        <div className="rounded-md border border-slate-800 bg-slate-900/40 p-3">
          <div className="mb-1 flex items-center gap-2">
            <h4 className="text-xs uppercase tracking-wide text-slate-500">AI brief</h4>
            <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
              {commentary.data.source === 'ai' ? 'AI' : 'local'} · advisory only
            </span>
          </div>
          <p className="whitespace-pre-wrap text-sm text-slate-300">{commentary.data.text}</p>
        </div>
      ) : null}
    </div>
  )
}
