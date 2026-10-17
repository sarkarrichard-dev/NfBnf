import { cn } from '../lib/cn'
import { useSetPaused, useTenant, type TenantNoticeItem } from '../hooks/useTenant'
import { Button } from './ui/Button'

// The server decides the state and writes the sentences; the browser only picks a colour.
const TONE: Record<TenantNoticeItem['level'], string> = {
  paused: 'border-[var(--acc)]/40 bg-[var(--acc)]/10 text-[var(--acc)]',
  tightened: 'border-[var(--warn)]/40 bg-[var(--warn)]/10 text-[var(--warn)]',
  stopped: 'border-[var(--down)]/40 bg-[var(--down)]/10 text-[var(--down)]',
}

/**
 * This account's notices (paused by you, size held or reduced, stopped for today).
 * Renders nothing while loading or when the endpoint is unreachable, so it never blocks the page.
 */
export function TenantNotice({ hideStopped }: { hideStopped: boolean }) {
  const tenant = useTenant()
  const setPaused = useSetPaused()
  const notices = (tenant.data?.notices ?? []).filter((n) => !(hideStopped && n.level === 'stopped'))
  if (notices.length === 0) return null

  return (
    <>
      {notices.map((n, i) => (
        <div
          key={`${n.level}-${i}`}
          role="status"
          className={cn(
            'mb-4 flex flex-wrap items-start justify-between gap-3 rounded-md border px-3 py-2 text-sm',
            TONE[n.level],
          )}
        >
          <div className="min-w-0 flex-1">
            <p className="font-semibold">{n.headline}</p>
            {n.detail ? <p className="mt-0.5 text-[12.5px] text-slate-300">{n.detail}</p> : null}
          </div>
          {n.level === 'paused' ? (
            // absolute false, never a toggle; also clears an unreadable pause setting
            <Button
              size="sm"
              variant="secondary"
              pending={setPaused.isPending}
              onClick={() => setPaused.mutate(false)}
            >
              Resume
            </Button>
          ) : null}
        </div>
      ))}
    </>
  )
}
