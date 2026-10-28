import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ShieldCheck } from 'lucide-react'
import { logs } from '../lib/api'
import type { ReviewStats } from '../lib/types'
import { Skeleton } from './ui/Skeleton'
import styles from './ReviewAccuracy.module.css'

const MAX_TEMPLATES = 5

/** Rounded down, so 100% only ever means "every value was right". */
function percent(unchanged: number, reviewed: number): number {
  return reviewed > 0 ? Math.floor((unchanged / reviewed) * 100) : 0
}

function plural(n: number, word: string): string {
  return `${n.toLocaleString()} ${word}${n === 1 ? '' : 's'}`
}

/** Overview panel: how often reviewed values were right as extracted, so users learn when to stop double-checking. */
export function ReviewAccuracy() {
  const [stats, setStats] = useState<ReviewStats | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let cancelled = false
    logs.reviewStats()
      .then((s) => { if (!cancelled) setStats(s) })
      .catch(() => { if (!cancelled) setFailed(true) })
    return () => { cancelled = true }
  }, [])

  if (failed) return null // optional panel: the rest of the Overview works without it

  return (
    <section className={styles.card} aria-labelledby="review-accuracy-title">
      <div className={styles.head}>
        <h2 id="review-accuracy-title" className={styles.title}>
          <ShieldCheck size={18} aria-hidden="true" /> How often is it right?
        </h2>
        <span className={styles.window}>Last {stats?.days ?? 30} days</span>
      </div>

      {!stats ? (
        <div className={styles.loading}>
          <Skeleton height={28} width="30%" />
          <Skeleton height={12} width="70%" />
        </div>
      ) : stats.fieldsReviewed === 0 ? (
        <p className={styles.empty}>
          No reviewed documents yet. When you check a document in{' '}
          <Link to="/logs?status=NEEDS_REVIEW">Needs review</Link>, we count how many values were already right, so you
          can see when it's safe to check less.
          {stats.noReviewDocuments > 0 && ` ${plural(stats.noReviewDocuments, 'document')} went through without needing review.`}
        </p>
      ) : (
        <>
          <div className={styles.summary}>
            <span className={styles.big}>{percent(stats.fieldsUnchanged, stats.fieldsReviewed)}%</span>
            <p className={styles.lead}>
              of {plural(stats.fieldsReviewed, 'reviewed value')} {stats.fieldsUnchanged === 1 ? 'was' : 'were'} right
              as extracted.
            </p>
          </div>
          <p className={styles.counts}>
            {plural(stats.reviewedDocuments, 'document')} reviewed · {stats.correctedDocuments} corrected ·{' '}
            {stats.noReviewDocuments.toLocaleString()} went through without review
          </p>

          {stats.templates.length > 0 && (
            <ul className={styles.templates}>
              {stats.templates.slice(0, MAX_TEMPLATES).map((t) => {
                const pct = percent(t.fieldsUnchanged, t.fieldsReviewed)
                return (
                  <li key={t.templateId} className={styles.row}>
                    <div className={styles.rowTop}>
                      <span className={styles.name}>{t.name}</span>
                      <span className={styles.rowPct}>{t.fieldsReviewed > 0 ? `${pct}%` : '—'}</span>
                    </div>
                    <div
                      className={styles.meter}
                      role="meter"
                      aria-label={`${t.name}: ${pct}% of reviewed values right`}
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={pct}
                    >
                      <span className={styles.fill} style={{ width: `${pct}%` }} />
                    </div>
                    <span className={styles.rowSub}>
                      {plural(t.documents, 'document')} · {plural(t.fieldsReviewed, 'value')}
                    </span>
                  </li>
                )
              })}
            </ul>
          )}
        </>
      )}
    </section>
  )
}
