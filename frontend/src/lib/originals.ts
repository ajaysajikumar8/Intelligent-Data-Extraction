import type { DocumentLogResponse, ExtractionStatus } from './types'

/** Shown wherever a user adds a document (ADR 018). Keep the wording identical everywhere. */
export const RETENTION_COPY = 'Originals are kept for 24 hours, or 30 days if they need your attention.'

/** Days after which the amber "act soon" styling kicks in. */
export const EXPIRY_WARN_DAYS = 7

const DAY_MS = 24 * 60 * 60 * 1000

/** Whole days left (rounded up), or 0 when the deadline is under a day away or passed. */
export function daysUntil(iso: string, now: number = Date.now()): number {
  return Math.max(0, Math.ceil((new Date(iso).getTime() - now) / DAY_MS))
}

export function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, { dateStyle: 'medium' })
}

const FLAGGED: ReadonlySet<ExtractionStatus> = new Set(['NEEDS_REVIEW', 'FAILED', 'UNMATCHED'])

export interface ExpiryNote {
  text: string
  /** Amber: deletion is close and the user still has something to do. */
  urgent: boolean
}

type ExpiryInput = Pick<DocumentLogResponse, 'status' | 'originalExpiresAt' | 'originalDeletedAt'>

/** One calm sentence about when the original goes away; null when there is nothing to say. */
export function describeExpiry(log: ExpiryInput, now: number = Date.now()): ExpiryNote | null {
  if (!log.originalExpiresAt || log.originalDeletedAt) return null

  if (log.status === 'SUCCESS') {
    return { text: `Original kept until ${formatDateTime(log.originalExpiresAt)}`, urgent: false }
  }
  if (!FLAGGED.has(log.status)) return null

  const days = daysUntil(log.originalExpiresAt, now)
  const when = days === 0 ? 'in less than a day' : days === 1 ? 'in 1 day' : `in ${days} days`
  const action =
    log.status === 'NEEDS_REVIEW' ? ' — review or discard'
      : log.status === 'FAILED' ? ' — retry or discard'
        : ''
  return { text: `Original deleted ${when}${action}`, urgent: days <= EXPIRY_WARN_DAYS }
}
