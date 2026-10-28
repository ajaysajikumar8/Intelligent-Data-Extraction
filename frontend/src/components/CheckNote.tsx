import { AlertTriangle, Info } from 'lucide-react'
import { Link } from 'react-router-dom'
import { hasOptions, describeOption, parseCheckPath } from '../lib/checks'
import { toLabel } from '../lib/fieldSpec'
import type { RememberHint } from '../lib/checks'
import type { DateFormat, DocumentCheck } from '../lib/types'
import styles from './CheckNote.module.css'

/** One-click answers for a check, and the "remember" offer that follows a pick. */
export interface CheckPicker {
  dateFormat: DateFormat
  canApply: (option: unknown) => boolean
  chosen: unknown
  hint: RememberHint | null
  /** Only the workspace owner can change preferences. */
  canRemember: boolean
  remember: boolean
  onPick: (option: unknown) => void
  onRememberChange: (value: boolean) => void
}

interface CheckNoteProps {
  check: DocumentCheck
  /** `field` shows the field name too (used in the summary at the top, where the field is not beside it). */
  showField?: boolean
  picker?: CheckPicker
}

function printed(original: unknown): string | null {
  return typeof original === 'string' || typeof original === 'number' ? String(original) : null
}

/** Where inside a list the check points, in words: "Row 2, Amount". */
function whereLabel(check: DocumentCheck, showField: boolean): string | null {
  const path = parseCheckPath(check.field)
  if (!path) return null
  const parts: string[] = []
  if (showField) parts.push(toLabel(path.field))
  if (path.row !== null) parts.push(`Row ${path.row + 1}`)
  if (path.column) parts.push(toLabel(path.column))
  return parts.length ? parts.join(', ') : null
}

/** A business check shown as a short note: the message, what was printed, and any one-click choices. */
export function CheckNote({ check, showField = false, picker }: CheckNoteProps) {
  const warning = check.severity === 'warning'
  const where = whereLabel(check, showField)
  const original = printed(check.original)
  const options = picker && hasOptions(check) ? check.options ?? [] : []
  const applicable = options.filter((o) => picker?.canApply(o))
  const Icon = warning ? AlertTriangle : Info

  return (
    <div className={styles.note} data-severity={check.severity}>
      <p className={styles.message}>
        <Icon size={13} aria-hidden="true" className={styles.icon} />
        <span>
          {where && <strong className={styles.where}>{where}: </strong>}
          {check.message}
        </span>
      </p>

      {original && <p className={styles.printed}>Printed as: <span className={styles.printedValue}>{original}</span></p>}

      {check.code === 'duplicate_document' && check.relatedDocumentId && (
        <Link className={styles.link} to={`/logs?doc=${encodeURIComponent(check.relatedDocumentId)}`}>
          View the earlier document
        </Link>
      )}

      {picker && applicable.length > 0 && (
        <div className={styles.options} role="group" aria-label="Choose the right value">
          {applicable.map((option, i) => (
            <button
              key={i}
              type="button"
              className={styles.option}
              aria-pressed={picker.chosen !== undefined && String(picker.chosen) === String(option)}
              onClick={() => picker.onPick(option)}
            >
              {describeOption(check, option, picker.dateFormat)}
            </button>
          ))}
        </div>
      )}

      {picker?.hint && picker.canRemember && (
        <label className={styles.remember}>
          <input
            type="checkbox"
            checked={picker.remember}
            onChange={(e) => picker.onRememberChange(e.target.checked)}
          />
          {picker.hint.label}
        </label>
      )}
    </div>
  )
}
