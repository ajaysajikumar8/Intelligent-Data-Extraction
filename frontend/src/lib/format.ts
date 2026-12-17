/** Display formatting for extracted values (Results table, ExtractedFields). */

export type ValueType = 'text' | 'number' | 'date' | 'money' | 'boolean' | 'list'

export function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function isEmptyValue(value: unknown): boolean {
  return value === null || value === undefined || value === ''
}

export function inferType(value: unknown): ValueType {
  if (typeof value === 'number') return 'number'
  if (typeof value === 'boolean') return 'boolean'
  if (Array.isArray(value)) return 'list'
  return 'text'
}

/** Text for a scalar value, or null when there is nothing to show. */
export function formatValue(value: unknown, type: ValueType = inferType(value)): string | null {
  if (isEmptyValue(value)) return null
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (type === 'money' && Number.isFinite(Number(value))) {
    return Number(value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  }
  if (typeof value === 'number') return value.toLocaleString(undefined, { maximumFractionDigits: 6 })
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}
