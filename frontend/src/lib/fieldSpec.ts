/**
 * Field-builder model for template schemas — mirrors backend/app/core/field_spec.py (ADR 016).
 *
 * A schema maps field keys to either a legacy type string ("string", "array of objects with a, b")
 * or a spec: { type, description?, required?, role?, items? }. The builder edits rows; a legacy
 * field the user leaves untouched is saved back exactly as it was, so opening and saving an old
 * template never changes how it extracts.
 */

export type FieldType = 'text' | 'number' | 'date' | 'money' | 'boolean' | 'list'

export const FIELD_TYPES: { value: FieldType; label: string; hint: string }[] = [
  { value: 'text', label: 'Text', hint: 'Names, numbers like INV-001, addresses' },
  { value: 'number', label: 'Number', hint: 'Quantities, counts' },
  { value: 'money', label: 'Amount', hint: 'Prices and totals, stored without currency symbol' },
  { value: 'date', label: 'Date', hint: 'Kept exactly as printed' },
  { value: 'boolean', label: 'Yes / No', hint: 'e.g. "Is paid"' },
  { value: 'list', label: 'Table / list', hint: 'Repeating rows such as line items' },
]

export type FieldRole =
  | 'vendor_name' | 'document_number' | 'document_date' | 'subtotal' | 'tax'
  | 'total' | 'currency' | 'document_type' | 'line_items'

/** What a field means. Optional; used later for checks, duplicate detection and exports. */
export const FIELD_ROLES: { value: FieldRole; label: string }[] = [
  { value: 'vendor_name', label: 'Sender / vendor' },
  { value: 'document_number', label: 'Document number' },
  { value: 'document_date', label: 'Document date' },
  { value: 'subtotal', label: 'Subtotal' },
  { value: 'tax', label: 'Tax' },
  { value: 'total', label: 'Total' },
  { value: 'currency', label: 'Currency' },
  { value: 'document_type', label: 'Document type' },
  { value: 'line_items', label: 'Line items' },
]

export const MAX_FIELDS = 60
export const MAX_LIST_COLUMNS = 30
export const MAX_DESCRIPTION = 300
const KEY_RE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/

export interface FieldRow {
  /** Stable React key; not saved. */
  id: string
  /** Saved key (snake_case). Derived from the label when the user renames the field. */
  key: string
  label: string
  /** 'custom' = a legacy value the builder can't represent; edit it in the JSON tab. */
  type: FieldType | 'custom'
  description: string
  required: boolean
  role: FieldRole | ''
  /** Columns of a list field (one level deep). */
  items: FieldRow[]
  /** Legacy value this row was read from, and a snapshot to tell whether the user changed it. */
  legacy?: unknown
  snapshot?: string
}

export interface FieldSpecValue {
  type: FieldType
  description?: string
  required?: boolean
  role?: FieldRole
  items?: Record<string, FieldSpecValue>
}

let nextId = 0
const newId = () => `f${++nextId}`

export function toKey(label: string): string {
  const key = label.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 64)
  if (!key) return ''
  return /^[0-9]/.test(key) ? `f_${key}`.slice(0, 64) : key
}

// Abbreviations shown in capitals in labels (`gstin` → `GSTIN`); the stored key is unchanged.
const ACRONYMS = new Set(['gst', 'gstin', 'vat', 'pan', 'tin', 'ein', 'po', 'sku', 'hsn', 'sac', 'id', 'iban', 'ifsc', 'swift', 'upi', 'url'])

export function toLabel(key: string): string {
  const words = key.split('_').filter(Boolean).map((w) => (ACRONYMS.has(w.toLowerCase()) ? w.toUpperCase() : w))
  if (words.length === 0) return key
  const text = words.join(' ')
  return text[0].toUpperCase() + text.slice(1)
}

export function emptyRow(type: FieldType = 'text'): FieldRow {
  return { id: newId(), key: '', label: '', type, description: '', required: false, role: '', items: [] }
}

export function isSpec(value: unknown): value is FieldSpecValue {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    && FIELD_TYPES.some((t) => t.value === (value as { type?: unknown }).type)
}

// ── Schema → rows ──────────────────────────────────────────────────────────

export function schemaToRows(schema: Record<string, unknown> | null | undefined): FieldRow[] {
  return Object.entries(schema ?? {}).map(([key, value]) => toRow(key, value))
}

function toRow(key: string, value: unknown): FieldRow {
  if (isSpec(value)) {
    return {
      id: newId(),
      key,
      label: toLabel(key),
      type: value.type,
      description: value.description ?? '',
      required: value.required === true,
      role: value.role ?? '',
      items: value.type === 'list' ? Object.entries(value.items ?? {}).map(([k, v]) => toRow(k, v)) : [],
    }
  }
  const row: FieldRow = { ...emptyRow(), key, label: toLabel(key), ...fromLegacy(value), legacy: value }
  row.snapshot = snapshot(row)
  return row
}

/** Best-effort reading of a legacy value; anything unrecognised becomes a locked 'custom' row. */
function fromLegacy(value: unknown): Pick<FieldRow, 'type' | 'items'> {
  if (typeof value !== 'string') return { type: 'custom', items: [] }
  const text = value.trim().toLowerCase()
  if (text === 'string') return { type: 'text', items: [] }
  if (text === 'number') return { type: 'number', items: [] }
  if (text === 'boolean') return { type: 'boolean', items: [] }
  const columns = /^array of objects with (.+)$/.exec(text)
  if (columns) {
    const names = columns[1].split(/,|\band\b/).map((s) => s.trim()).filter(Boolean)
    if (names.length && names.every((n) => KEY_RE.test(toKey(n)))) {
      return { type: 'list', items: names.map((n) => ({ ...emptyRow(), key: toKey(n), label: toLabel(toKey(n)) })) }
    }
  }
  return { type: 'custom', items: [] }
}

function snapshot(row: FieldRow): string {
  const strip = (r: FieldRow): unknown => ({ ...r, id: undefined, legacy: undefined, snapshot: undefined, items: r.items.map(strip) })
  return JSON.stringify(strip(row))
}

// ── Rows → schema ──────────────────────────────────────────────────────────

export function rowsToSchema(rows: FieldRow[]): Record<string, unknown> {
  const schema: Record<string, unknown> = {}
  for (const row of rows) schema[row.key] = toValue(row)
  return schema
}

function toValue(row: FieldRow): unknown {
  // Untouched legacy fields (and every custom one) are written back verbatim.
  if (row.legacy !== undefined && (row.type === 'custom' || snapshot(row) === row.snapshot)) return row.legacy
  const spec: FieldSpecValue = { type: row.type as FieldType }
  if (row.description.trim()) spec.description = row.description.trim()
  if (row.required) spec.required = true
  if (row.role) spec.role = row.role
  if (row.type === 'list') {
    spec.items = {}
    for (const col of row.items) spec.items[col.key] = toValue({ ...col, legacy: undefined }) as FieldSpecValue
  }
  return spec
}

// ── Validation (same rules as the API, so errors show next to the field) ──

/** Problems keyed by row id ('' = whole template). Empty object = valid. */
export function validateRows(rows: FieldRow[]): Record<string, string> {
  const errors: Record<string, string> = {}
  if (rows.length === 0) errors[''] = 'Add at least one field.'
  if (rows.length > MAX_FIELDS) errors[''] = `A template can have at most ${MAX_FIELDS} fields.`
  checkKeys(rows, errors)
  const roles = new Map<string, string>()
  for (const row of rows) {
    if (row.role) {
      const other = roles.get(row.role)
      if (other) errors[row.id] ??= `"${FIELD_ROLES.find((r) => r.value === row.role)?.label}" is already used by "${other}".`
      else roles.set(row.role, row.label || row.key)
    }
    if (row.description.length > MAX_DESCRIPTION) errors[row.id] ??= `Keep the hint under ${MAX_DESCRIPTION} characters.`
    if (row.type === 'list') {
      if (row.items.length === 0) errors[row.id] ??= 'Add at least one column.'
      if (row.items.length > MAX_LIST_COLUMNS) errors[row.id] ??= `At most ${MAX_LIST_COLUMNS} columns.`
      checkKeys(row.items, errors)
      for (const col of row.items) {
        if (col.type === 'list') errors[col.id] ??= 'A column cannot be another table.'
      }
    }
  }
  return errors
}

function checkKeys(rows: FieldRow[], errors: Record<string, string>) {
  const seen = new Set<string>()
  for (const row of rows) {
    if (!row.key) errors[row.id] ??= 'Give this field a name.'
    else if (row.type !== 'custom' && !KEY_RE.test(row.key)) errors[row.id] ??= 'Start the name with a letter.'
    else if (seen.has(row.key)) errors[row.id] ??= 'Another field already has this name.'
    seen.add(row.key)
  }
}
