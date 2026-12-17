/**
 * Helpers for the NEEDS_REVIEW screen: turn an extraction into editable text fields and back.
 * Values are edited as text, then parsed per field type, so a typo ("12,5") becomes a field
 * error instead of silently turning into null.
 */

import { isSpec } from './fieldSpec'
import { parseCheckPath, warningsOf } from './checks'
import type { DocumentCheck } from './types'

export type FieldKind = 'string' | 'number' | 'integer' | 'boolean' | 'json'
export type Confidence = 'High' | 'Medium' | 'Low'

export interface ReviewField {
  key: string
  kind: FieldKind
  confidence: Confidence | null
  /** True when a business check left a warning on this field (ADR 017). */
  hasWarning: boolean
}

const SCHEMA_KINDS: Record<string, FieldKind> = {
  string: 'string',
  number: 'number',
  integer: 'integer',
  boolean: 'boolean',
  array: 'json',
  object: 'json',
}

// Field-builder spec types (lib/fieldSpec.ts)
const SPEC_KINDS: Record<string, FieldKind> = {
  text: 'string',
  date: 'string',
  number: 'number',
  money: 'number',
  boolean: 'boolean',
  list: 'json',
}

function schemaKind(value: unknown): FieldKind | undefined {
  if (isSpec(value)) return SPEC_KINDS[value.type]
  // Library templates describe some types in words ('array of objects with ...'): use the first word.
  return SCHEMA_KINDS[String(value ?? '').toLowerCase().split(/\s+/)[0]]
}

function inferKind(value: unknown): FieldKind {
  if (typeof value === 'number') return 'number'
  if (typeof value === 'boolean') return 'boolean'
  if (value !== null && typeof value === 'object') return 'json'
  return 'string'
}

/** Fields to review: template schema order first, then any extra keys the AI returned. */
export function buildFields(
  extracted: Record<string, unknown>,
  schema: Record<string, unknown> | null,
  scores: Record<string, Confidence> | null,
  checks: DocumentCheck[] | null = null,
): ReviewField[] {
  const keys = [...Object.keys(schema ?? {}), ...Object.keys(extracted).filter((k) => !schema || !(k in schema))]
  const warned = new Set(warningsOf(checks).map((c) => parseCheckPath(c.field)?.field))
  const fields = keys.map((key): ReviewField => ({
    key,
    kind: schemaKind(schema?.[key]) ?? inferKind(extracted[key]),
    confidence: scores?.[key] ?? null,
    hasWarning: warned.has(key),
  }))
  // Fields the AI was unsure about, or a check flagged, come first: that is where the user's attention is needed.
  const rank = (f: ReviewField) => (f.hasWarning || f.confidence === 'Low' ? 0 : f.confidence === 'Medium' ? 1 : 2)
  return fields.every((f) => rank(f) === 2) ? fields : [...fields].sort((a, b) => rank(a) - rank(b))
}

/** Whether a field needs the reviewer's attention (low/medium confidence or a warning). */
export function needsAttention(f: ReviewField): boolean {
  return f.hasWarning || f.confidence === 'Low' || f.confidence === 'Medium'
}

export function toDraft(value: unknown, kind: FieldKind): string {
  if (value === null || value === undefined) return ''
  if (kind === 'json') return JSON.stringify(value, null, 2)
  return String(value)
}

export type ParseResult = { ok: true; value: unknown } | { ok: false; error: string }

export function parseDraft(draft: string, kind: FieldKind): ParseResult {
  const text = draft.trim()
  if (text === '') return { ok: true, value: null }
  switch (kind) {
    case 'string':
      return { ok: true, value: draft }
    case 'number':
    case 'integer': {
      const n = Number(text)
      if (!Number.isFinite(n)) return { ok: false, error: 'Enter a number, for example 1250.50' }
      if (kind === 'integer' && !Number.isInteger(n)) return { ok: false, error: 'Enter a whole number' }
      return { ok: true, value: n }
    }
    case 'boolean':
      if (text === 'true' || text === 'false') return { ok: true, value: text === 'true' }
      return { ok: false, error: 'Choose yes or no' }
    case 'json':
      try {
        return { ok: true, value: JSON.parse(text) }
      } catch {
        return { ok: false, error: 'Enter valid JSON, for example ["a", "b"]' }
      }
  }
}

/** Parse every draft; returns the corrected object, or per-field errors if any value is invalid. */
export function parseAll(
  fields: ReviewField[],
  drafts: Record<string, string>,
): { ok: true; value: Record<string, unknown> } | { ok: false; errors: Record<string, string> } {
  const value: Record<string, unknown> = {}
  const errors: Record<string, string> = {}
  for (const f of fields) {
    const res = parseDraft(drafts[f.key] ?? '', f.kind)
    if (res.ok) value[f.key] = res.value
    else errors[f.key] = res.error
  }
  return Object.keys(errors).length ? { ok: false, errors } : { ok: true, value }
}
