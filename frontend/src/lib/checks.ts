/**
 * Helpers for business checks (ADR 017): where a check belongs on the form, how its one-click
 * options are labelled and applied, and which workspace preference a choice implies.
 */

import type {
  DateFormat,
  DateOrder,
  DecimalSeparator,
  DocumentCheck,
  WorkspacePreferencesUpdate,
  WorkspaceResponse,
} from './types'

/** Codes whose `options` the reviewer can pick with one click. */
const PICKABLE = new Set(['date_ambiguous', 'date_order_mismatch', 'date_two_digit_year', 'amount_ambiguous'])

export function hasOptions(check: DocumentCheck): boolean {
  return PICKABLE.has(check.code) && Array.isArray(check.options) && check.options.length > 0
}

export function checkId(check: DocumentCheck): string {
  return `${check.code}|${check.field ?? ''}`
}

// ── Paths ──────────────────────────────────────────────────────────────────

export interface CheckPath {
  /** Top-level field the check belongs to ("line_items" for "line_items[0].amount"). */
  field: string
  /** Zero-based row inside a list field. */
  row: number | null
  column: string | null
}

export function parseCheckPath(path: string | undefined): CheckPath | null {
  if (!path) return null
  const m = /^([^.[\]]+)(?:\[(\d+)\])?(?:\.(.+))?$/.exec(path)
  if (!m) return null
  return { field: m[1], row: m[2] === undefined ? null : Number(m[2]), column: m[3] ?? null }
}

export interface PlacedChecks {
  byField: Record<string, DocumentCheck[]>
  /** Checks with no field, or a field that is not on the form. */
  unplaced: DocumentCheck[]
}

export function placeChecks(checks: DocumentCheck[] | null | undefined, fieldKeys: string[]): PlacedChecks {
  const keys = new Set(fieldKeys)
  const byField: Record<string, DocumentCheck[]> = {}
  const unplaced: DocumentCheck[] = []
  for (const check of checks ?? []) {
    const root = parseCheckPath(check.field)?.field
    if (root && keys.has(root)) (byField[root] ??= []).push(check)
    else unplaced.push(check)
  }
  return { byField, unplaced }
}

export function warningsOf(checks: DocumentCheck[] | null | undefined): DocumentCheck[] {
  return (checks ?? []).filter((c) => c.severity === 'warning')
}

// ── Draft values ───────────────────────────────────────────────────────────

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v)
}

/** Current value a check points at, read from the field's text draft. */
export function readDraftValue(draft: string, path: CheckPath): unknown {
  if (path.row === null) return draft
  try {
    const list: unknown = JSON.parse(draft)
    const row = Array.isArray(list) ? list[path.row] : undefined
    return isRecord(row) && path.column ? row[path.column] : undefined
  } catch {
    return undefined
  }
}

/** The field's draft with the checked value replaced, or null if the draft cannot take it. */
export function writeDraftValue(draft: string, path: CheckPath, value: unknown): string | null {
  if (path.row === null) return String(value)
  try {
    const list: unknown = JSON.parse(draft)
    const row = Array.isArray(list) ? list[path.row] : undefined
    if (!Array.isArray(list) || !isRecord(row) || !path.column) return null
    row[path.column] = value
    return JSON.stringify(list, null, 2)
  } catch {
    return null
  }
}

export function sameValue(a: unknown, b: unknown): boolean {
  return a !== undefined && b !== undefined && String(a) === String(b)
}

// ── Option labels ──────────────────────────────────────────────────────────

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

interface DateParts { year: number; month: number; day: number }

/** Read a date written in the workspace's saved format (ISO 2026-04-05, DMY 05/04/2026, MDY 04/05/2026). */
export function parseSavedDate(text: unknown, format: DateFormat): DateParts | null {
  if (typeof text !== 'string') return null
  const iso = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text.trim())
  if (iso) return { year: Number(iso[1]), month: Number(iso[2]), day: Number(iso[3]) }
  const slash = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(text.trim())
  if (!slash || format === 'ISO') return null
  const [a, b] = [Number(slash[1]), Number(slash[2])]
  return format === 'DMY'
    ? { year: Number(slash[3]), month: b, day: a }
    : { year: Number(slash[3]), month: a, day: b }
}

/** "5 Apr 2026": a button label nobody can misread. Falls back to the raw option. */
export function describeOption(check: DocumentCheck, option: unknown, dateFormat: DateFormat): string {
  if (check.code === 'amount_ambiguous') return formatAmount(option)
  const parts = parseSavedDate(option, dateFormat)
  return parts && MONTHS[parts.month - 1] ? `${parts.day} ${MONTHS[parts.month - 1]} ${parts.year}` : String(option)
}

export function formatAmount(value: unknown): string {
  const n = Number(value)
  return Number.isFinite(n) ? n.toLocaleString('en-US', { maximumFractionDigits: 6 }) : String(value)
}

// ── "Remember this" ────────────────────────────────────────────────────────

export type RememberHint =
  | { pref: 'dateOrder'; value: DateOrder; label: string; saved: string }
  | { pref: 'decimalSeparator'; value: DecimalSeparator; label: string; saved: string }

const DATE_HINTS: Record<DateOrder, string> = { DMY: 'put the day first', MDY: 'put the month first' }
const AMOUNT_HINTS: Record<DecimalSeparator, string> = { DOT: 'use a dot for decimals', COMMA: 'use a comma for decimals' }

function dateHint(value: DateOrder): RememberHint {
  return {
    pref: 'dateOrder',
    value,
    label: `Remember: our documents ${DATE_HINTS[value]}`,
    saved: `Saved: dates in your documents ${DATE_HINTS[value]}`,
  }
}

function amountHint(value: DecimalSeparator): RememberHint {
  return {
    pref: 'decimalSeparator',
    value,
    label: `Remember: our documents ${AMOUNT_HINTS[value]}`,
    saved: `Saved: amounts in your documents ${AMOUNT_HINTS[value]}`,
  }
}

/** What picking `option` says about how this workspace's documents are written; null if it says nothing. */
export function deriveRemember(check: DocumentCheck, option: unknown, dateFormat: DateFormat): RememberHint | null {
  const original = typeof check.original === 'string' || typeof check.original === 'number' ? String(check.original) : ''

  if (check.code === 'date_ambiguous' || check.code === 'date_order_mismatch') {
    const printed = /^\s*(\d{1,2})\D+(\d{1,2})\D+\d{2,4}\s*$/.exec(original)
    const picked = parseSavedDate(option, dateFormat)
    if (!printed || !picked) return null
    const [first, second] = [Number(printed[1]), Number(printed[2])]
    if (first === second) return null
    if (picked.day === first && picked.month === second) return dateHint('DMY')
    if (picked.day === second && picked.month === first) return dateHint('MDY')
    return null
  }

  if (check.code === 'amount_ambiguous' && check.options && check.options.length === 2) {
    const mark = /[.,]/.exec(original)?.[0]
    if (!mark) return null
    const asThousands = sameValue(option, check.options[0])
    const asDecimal = sameValue(option, check.options[1])
    if (asThousands === asDecimal) return null
    // The printed mark groups thousands (so the other one is the decimal mark) or is the decimal mark itself.
    const decimalMark = asDecimal ? mark : mark === ',' ? '.' : ','
    return amountHint(decimalMark === '.' ? 'DOT' : 'COMMA')
  }
  return null
}

/** One preferences update from the remembered choices; null when nothing would change. */
export function buildPreferenceUpdate(
  hints: RememberHint[],
  current: WorkspaceResponse | null,
): { update: WorkspacePreferencesUpdate; saved: string[] } | null {
  const update: WorkspacePreferencesUpdate = {}
  const saved: string[] = []
  for (const hint of hints) {
    if (hint.pref in update || current?.[hint.pref] === hint.value) continue // first answer wins; skip no-ops
    if (hint.pref === 'dateOrder') update.dateOrder = hint.value
    else update.decimalSeparator = hint.value
    saved.push(hint.saved)
  }
  return saved.length ? { update, saved } : null
}
