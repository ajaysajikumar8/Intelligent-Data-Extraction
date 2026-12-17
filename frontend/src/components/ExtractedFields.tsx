import { useMemo } from 'react'
import { AlertTriangle } from 'lucide-react'
import { Link } from 'react-router-dom'
import { isSpec, toLabel } from '../lib/fieldSpec'
import { formatValue, isEmptyValue, isPlainRecord, type ValueType } from '../lib/format'
import { parseCheckPath, placeChecks } from '../lib/checks'
import { buildFields, needsAttention, type Confidence } from '../lib/review'
import type { DocumentCheck } from '../lib/types'
import styles from './ExtractedFields.module.css'

/** Small table for a list of objects (line items) or a single nested object. */
export function ValueTable({ rows }: { rows: Record<string, unknown>[] }) {
  const columns = useMemo(() => [...new Set(rows.flatMap((r) => Object.keys(r)))], [rows])
  return (
    <div className={styles.tableWrap}>
      <table className={styles.table}>
        <thead>
          <tr>{columns.map((c) => <th key={c} className={styles.th}>{toLabel(c)}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {columns.map((c) => {
                const text = formatValue(row[c])
                return (
                  <td key={c} className={typeof row[c] === 'number' ? styles.num : undefined}>
                    {text ?? <span className={styles.muted}>—</span>}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function FieldValue({ value, type }: { value: unknown; type?: ValueType }) {
  if (isEmptyValue(value)) return <span className={styles.muted}>Not found</span>
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className={styles.muted}>No items</span>
    if (value.every(isPlainRecord)) return <ValueTable rows={value} />
    return (
      <ul className={styles.chips}>
        {value.map((v, i) => <li key={i} className={styles.chip}>{formatValue(v)}</li>)}
      </ul>
    )
  }
  if (isPlainRecord(value)) return <ValueTable rows={[value]} />
  return <span className={styles.value}>{formatValue(value, type)}</span>
}

const MAX_NOTES = 3

/** "Row 2, Amount: " for checks that point inside a list; empty otherwise. */
function rowPrefix(check: DocumentCheck, showField: boolean): string {
  const path = parseCheckPath(check.field)
  if (!path) return ''
  const parts: string[] = []
  if (showField) parts.push(toLabel(path.field))
  if (path.row !== null) parts.push(`Row ${path.row + 1}`)
  if (path.column) parts.push(toLabel(path.column))
  return parts.length ? `${parts.join(', ')}: ` : ''
}

/** Quiet notes under a finished document's values: what was printed, credit-note signs, leftover warnings. */
function CheckNotes({ checks, showField = false }: { checks: DocumentCheck[]; showField?: boolean }) {
  if (checks.length === 0) return null
  const shown = checks.slice(0, MAX_NOTES)
  return (
    <ul className={styles.notes}>
      {shown.map((check, i) => (
        <li key={i} className={styles.note} data-severity={check.severity}>
          {rowPrefix(check, showField)}{check.message}
          {check.code === 'duplicate_document' && check.relatedDocumentId && (
            <> <Link to={`/logs?doc=${encodeURIComponent(check.relatedDocumentId)}`}>View the earlier document</Link></>
          )}
        </li>
      ))}
      {checks.length > shown.length && <li className={styles.note}>and {checks.length - shown.length} more</li>}
    </ul>
  )
}

interface ExtractedFieldsProps {
  extracted: Record<string, unknown>
  /** Template schema: sets field order and which numbers are money. */
  schema?: Record<string, unknown> | null
  scores?: Record<string, Confidence> | null
  /** Business checks (ADR 017): shown as quiet notes; warnings also flag and sort their field. */
  checks?: DocumentCheck[] | null
}

/** Read-only label/value list of an extraction. Fields the AI was unsure about are flagged and listed first. */
export function ExtractedFields({ extracted, schema = null, scores = null, checks = null }: ExtractedFieldsProps) {
  const fields = useMemo(() => buildFields(extracted, schema, scores, checks), [extracted, schema, scores, checks])
  const placed = useMemo(() => placeChecks(checks, fields.map((f) => f.key)), [checks, fields])
  if (fields.length === 0) return <p className={styles.muted}>No data extracted.</p>

  return (
    <>
      {placed.unplaced.length > 0 && <CheckNotes checks={placed.unplaced} showField />}
      <dl className={styles.list}>
        {fields.map((f) => {
          const spec = schema?.[f.key]
          const flagged = needsAttention(f)
          const level = f.confidence === 'Low' ? 'Low' : 'Medium'
          return (
            <div key={f.key} className={styles.field} data-level={flagged ? level : undefined}>
              <dt className={styles.label}>
                {toLabel(f.key)}
                {flagged && (
                  <span className={styles.badge} data-level={level}>
                    <AlertTriangle size={11} aria-hidden="true" /> Check this
                  </span>
                )}
              </dt>
              <dd className={styles.dd}>
                <FieldValue value={extracted[f.key]} type={isSpec(spec) ? spec.type : undefined} />
                <CheckNotes checks={placed.byField[f.key] ?? []} />
              </dd>
            </div>
          )
        })}
      </dl>
    </>
  )
}
