import { useEffect, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { Clock, X } from 'lucide-react'
import { logs } from '../lib/api'
import { EXPIRY_WARN_DAYS } from '../lib/originals'
import type { ExpiringOriginal } from '../lib/types'
import styles from './ExpiringBanner.module.css'

const DISMISSED_KEY = 'ide:expiring-banner-dismissed'
const MIN_REFETCH_MS = 60_000

/** Identifies the set of documents the user dismissed, so a *new* flagged document brings the banner back. */
function signature(items: ExpiringOriginal[]): string {
  return items.map((i) => i.id).sort().join(',')
}

function readDismissed(): string | null {
  try {
    return sessionStorage.getItem(DISMISSED_KEY)
  } catch {
    return null // storage unavailable: the banner simply reappears
  }
}

function writeDismissed(value: string) {
  try {
    sessionStorage.setItem(DISMISSED_KEY, value)
  } catch {
    // Session-only convenience; nothing to do.
  }
}

/** Reminder (ADR 018): flagged documents whose originals are about to be deleted. Hidden when none. */
export function ExpiringBanner() {
  const { pathname } = useLocation()
  const [items, setItems] = useState<ExpiringOriginal[]>([])
  const [dismissed, setDismissed] = useState<string | null>(readDismissed)
  const lastFetch = useRef(0)

  // On mount and on route change, at most once a minute.
  useEffect(() => {
    if (Date.now() - lastFetch.current < MIN_REFETCH_MS) return
    lastFetch.current = Date.now()
    let cancelled = false
    let settled = false
    logs.expiring(EXPIRY_WARN_DAYS)
      .then((data) => { if (!cancelled) setItems(data) })
      .catch(() => { lastFetch.current = 0 }) // transient: try again on the next navigation
      .finally(() => { settled = true })
    return () => {
      cancelled = true
      // A fetch cut short (unmount, StrictMode's double mount) must not use up the throttle.
      if (!settled) lastFetch.current = 0
    }
  }, [pathname])

  if (items.length === 0 || dismissed === signature(items)) return null

  const dismiss = () => {
    const sig = signature(items)
    writeDismissed(sig)
    setDismissed(sig)
  }

  const many = items.length > 1
  return (
    <div className={styles.banner} role="status">
      <Clock size={18} className={styles.icon} aria-hidden="true" />
      <p className={styles.text}>
        <strong>{many ? `${items.length} documents need` : '1 document needs'} your attention:</strong>{' '}
        {many ? 'their originals' : 'its original'} will be deleted within {EXPIRY_WARN_DAYS} days.
      </p>
      <Link to="/logs" className={styles.link}>Review now</Link>
      <button type="button" className={styles.dismiss} onClick={dismiss} aria-label="Dismiss reminder">
        <X size={16} />
      </button>
    </div>
  )
}
