import { useState } from 'react'
import { ArrowDown, ArrowUp, ChevronDown, ChevronRight, Plus, Trash2 } from 'lucide-react'
import {
  FIELD_ROLES, FIELD_TYPES, MAX_DESCRIPTION, MAX_FIELDS, MAX_LIST_COLUMNS,
  emptyRow, toKey, type FieldRole, type FieldRow, type FieldType,
} from '../lib/fieldSpec'
import { Button } from './ui/Button'
import styles from './FieldBuilder.module.css'

interface FieldBuilderProps {
  rows: FieldRow[]
  onChange: (rows: FieldRow[]) => void
  errors: Record<string, string>
}

interface RowEditorProps {
  row: FieldRow
  index: number
  count: number
  isColumn: boolean
  errors: Record<string, string>
  onChange: (row: FieldRow) => void
  onMove: (delta: -1 | 1) => void
  onRemove: () => void
}

const COLUMN_TYPES = FIELD_TYPES.filter((t) => t.value !== 'list')

/** Replace, move or remove one entry of a list without mutating it. */
function replaceAt<T>(items: T[], index: number, item: T): T[] {
  return items.map((it, i) => (i === index ? item : it))
}

function moveAt<T>(items: T[], index: number, delta: -1 | 1): T[] {
  const target = index + delta
  if (target < 0 || target >= items.length) return items
  const next = [...items]
  ;[next[index], next[target]] = [next[target], next[index]]
  return next
}

function RowEditor({ row, index, count, isColumn, errors, onChange, onMove, onRemove }: RowEditorProps) {
  const [showMore, setShowMore] = useState(row.role !== '')
  const error = errors[row.id]
  const fid = `fb-${row.id}`
  const types = isColumn ? COLUMN_TYPES : FIELD_TYPES
  const typeHint = FIELD_TYPES.find((t) => t.value === row.type)?.hint
  const name = row.label || (isColumn ? 'column' : 'field')

  const patch = (changes: Partial<FieldRow>) => onChange({ ...row, ...changes })

  const changeType = (type: FieldType) => {
    const items = type === 'list' && row.items.length === 0 ? [emptyRow()] : row.items
    patch({ type, items })
  }

  const actions = (
    <div className={styles.actions}>
      <button type="button" className={styles.iconBtn} onClick={() => onMove(-1)} disabled={index === 0} aria-label={`Move ${name} up`}>
        <ArrowUp size={14} />
      </button>
      <button type="button" className={styles.iconBtn} onClick={() => onMove(1)} disabled={index === count - 1} aria-label={`Move ${name} down`}>
        <ArrowDown size={14} />
      </button>
      <button type="button" className={`${styles.iconBtn} ${styles.danger}`} onClick={onRemove} aria-label={`Delete ${name}`}>
        <Trash2 size={14} />
      </button>
    </div>
  )

  if (row.type === 'custom') {
    return (
      <div className={`${styles.row} ${styles.custom}`}>
        <div className={styles.customRow}>
          <div className={styles.customInfo}>
            <code className={styles.key}>{row.key}</code>
            <span className={styles.help}>Custom type — edit in the JSON tab</span>
          </div>
          {actions}
        </div>
        {error && <p className={styles.error} role="alert">{error}</p>}
      </div>
    )
  }

  return (
    <div className={`${styles.row} ${error ? styles.rowError : ''}`}>
      <div className={styles.main}>
        <div className={`${styles.field} ${styles.name}`}>
          <label htmlFor={`${fid}-label`} className={styles.label}>{isColumn ? 'Column name' : 'Name'}</label>
          <input
            id={`${fid}-label`}
            className={styles.control}
            value={row.label}
            onChange={(e) => patch({ label: e.target.value, key: toKey(e.target.value) })}
            placeholder={isColumn ? 'e.g. Quantity' : 'e.g. Invoice number'}
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? `${fid}-error` : undefined}
          />
        </div>
        <div className={`${styles.field} ${styles.type}`}>
          <label htmlFor={`${fid}-type`} className={styles.label}>Type</label>
          <select
            id={`${fid}-type`}
            className={styles.control}
            value={row.type}
            title={typeHint}
            onChange={(e) => changeType(e.target.value as FieldType)}
          >
            {types.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
          </select>
        </div>
        <label className={styles.required}>
          <input type="checkbox" checked={row.required} onChange={(e) => patch({ required: e.target.checked })} />
          Required
        </label>
        {actions}
      </div>

      <div className={styles.field}>
        <label htmlFor={`${fid}-desc`} className={styles.label}>Hint for the AI (optional)</label>
        <input
          id={`${fid}-desc`}
          className={styles.control}
          value={row.description}
          maxLength={MAX_DESCRIPTION}
          onChange={(e) => patch({ description: e.target.value })}
          placeholder="Where to find it or how it is formatted"
        />
      </div>
      {typeHint && <span className={styles.help}>{typeHint}</span>}

      {!isColumn && (
        <>
          <button
            type="button"
            className={styles.moreToggle}
            aria-expanded={showMore}
            aria-controls={`${fid}-more`}
            onClick={() => setShowMore((v) => !v)}
          >
            {showMore ? <ChevronDown size={13} /> : <ChevronRight size={13} />} More
          </button>
          {showMore && (
            <div id={`${fid}-more`} className={`${styles.field} ${styles.role}`}>
              <label htmlFor={`${fid}-role`} className={styles.label}>Meaning (optional)</label>
              <select
                id={`${fid}-role`}
                className={styles.control}
                value={row.role}
                onChange={(e) => patch({ role: e.target.value as FieldRole | '' })}
              >
                <option value="">—</option>
                {FIELD_ROLES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
              </select>
            </div>
          )}
        </>
      )}

      {row.type === 'list' && (
        <div className={styles.columns}>
          <FieldList
            rows={row.items}
            onChange={(items) => patch({ items })}
            errors={errors}
            isColumn
          />
        </div>
      )}

      {error && <p id={`${fid}-error`} className={styles.error} role="alert">{error}</p>}
    </div>
  )
}

interface FieldListProps extends FieldBuilderProps {
  isColumn?: boolean
}

function FieldList({ rows, onChange, errors, isColumn = false }: FieldListProps) {
  const max = isColumn ? MAX_LIST_COLUMNS : MAX_FIELDS
  return (
    <div className={styles.list}>
      {rows.map((row, i) => (
        <RowEditor
          key={row.id}
          row={row}
          index={i}
          count={rows.length}
          isColumn={isColumn}
          errors={errors}
          onChange={(next) => onChange(replaceAt(rows, i, next))}
          onMove={(delta) => onChange(moveAt(rows, i, delta))}
          onRemove={() => onChange(rows.filter((_, j) => j !== i))}
        />
      ))}
      <div>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          disabled={rows.length >= max}
          onClick={() => onChange([...rows, emptyRow()])}
        >
          <Plus size={13} /> {isColumn ? 'Add column' : 'Add field'}
        </Button>
        {rows.length >= max && <span className={styles.help}> Limit of {max} reached.</span>}
      </div>
    </div>
  )
}

export function FieldBuilder({ rows, onChange, errors }: FieldBuilderProps) {
  return (
    <div className={styles.builder}>
      {errors[''] && <p className={styles.error} role="alert">{errors['']}</p>}
      <FieldList rows={rows} onChange={onChange} errors={errors} />
    </div>
  )
}
