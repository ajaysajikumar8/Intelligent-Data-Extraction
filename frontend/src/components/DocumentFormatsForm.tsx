import { useId, useState } from 'react'
import toast from 'react-hot-toast'
import { savePreferences, useIsOwner, useWorkspace } from '../hooks/useWorkspace'
import type { DateFormat, DateOrder, DecimalSeparator, WorkspacePreferencesUpdate } from '../lib/types'
import { Button } from './ui/Button'
import styles from './DocumentFormatsForm.module.css'

interface Choice<T extends string> {
  /** null = "ask me when unsure". */
  value: T | null
  label: string
  note?: string
}

const DATE_ORDER_CHOICES: Choice<DateOrder>[] = [
  { value: 'DMY', label: 'Day first', note: '05/04/2026 is 5 April' },
  { value: 'MDY', label: 'Month first', note: '05/04/2026 is May 4' },
  { value: null, label: 'Ask me when unsure', note: 'Anything that could be read two ways is flagged for review' },
]

const DATE_FORMAT_CHOICES: Choice<DateFormat>[] = [
  { value: 'ISO', label: '2026-04-05', note: 'Recommended: sorts correctly in Excel' },
  { value: 'DMY', label: '05/04/2026', note: 'Day first' },
  { value: 'MDY', label: '04/05/2026', note: 'Month first' },
]

const DECIMAL_CHOICES: Choice<DecimalSeparator>[] = [
  { value: 'DOT', label: '1,234.56', note: 'India, UK, US' },
  { value: 'COMMA', label: '1.234,56', note: 'Most of Europe' },
  { value: null, label: 'Ask me when unsure', note: 'Amounts like 1,234 are flagged for review' },
]

interface RadioGroupProps<T extends string> {
  legend: string
  hint?: string
  choices: Choice<T>[]
  value: T | null
  disabled: boolean
  onChange: (value: T | null) => void
}

function RadioGroup<T extends string>({ legend, hint, choices, value, disabled, onChange }: RadioGroupProps<T>) {
  const name = useId()
  return (
    <fieldset className={styles.group} disabled={disabled}>
      <legend className={styles.legend}>{legend}</legend>
      {hint && <p className={styles.groupHint}>{hint}</p>}
      <div className={styles.choices}>
        {choices.map((c) => (
          <label key={c.value ?? 'ask'} className={styles.choice} data-checked={c.value === value}>
            <input
              type="radio"
              name={name}
              className={styles.radio}
              checked={c.value === value}
              onChange={() => onChange(c.value)}
            />
            <span className={styles.choiceText}>
              <span className={styles.choiceLabel}>{c.label}</span>
              {c.note && <span className={styles.choiceNote}>{c.note}</span>}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  )
}

interface Prefs {
  dateOrder: DateOrder | null
  dateFormat: DateFormat
  decimalSeparator: DecimalSeparator | null
}

/** How this workspace's documents write dates and amounts, and how results are saved (ADR 017). */
export function DocumentFormatsForm() {
  const workspace = useWorkspace()
  const isOwner = useIsOwner()
  const [edit, setEdit] = useState<Prefs | null>(null)
  const [saving, setSaving] = useState(false)

  if (!workspace) return <p className={styles.note}>Loading…</p>

  const saved: Prefs = {
    dateOrder: workspace.dateOrder ?? null,
    dateFormat: workspace.dateFormat ?? 'ISO',
    decimalSeparator: workspace.decimalSeparator ?? null,
  }
  const value = edit ?? saved
  const dirty = edit !== null && (
    edit.dateOrder !== saved.dateOrder ||
    edit.dateFormat !== saved.dateFormat ||
    edit.decimalSeparator !== saved.decimalSeparator
  )
  const change = (patch: Partial<Prefs>) => setEdit({ ...value, ...patch })

  const save = async () => {
    const update: WorkspacePreferencesUpdate = {
      dateOrder: value.dateOrder,
      dateFormat: value.dateFormat,
      decimalSeparator: value.decimalSeparator,
    }
    setSaving(true)
    try {
      await savePreferences(update)
      setEdit(null)
      toast.success('Document formats saved')
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : 'Could not save document formats')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className={styles.form}>
      <RadioGroup
        legend="How dates are printed in your documents"
        choices={DATE_ORDER_CHOICES}
        value={value.dateOrder}
        disabled={!isOwner || saving}
        onChange={(dateOrder) => change({ dateOrder })}
      />
      <RadioGroup
        legend="How dates are saved in results and exports"
        hint="All three examples are 5 April 2026."
        choices={DATE_FORMAT_CHOICES}
        value={value.dateFormat}
        disabled={!isOwner || saving}
        onChange={(dateFormat) => change({ dateFormat: dateFormat ?? 'ISO' })}
      />
      <RadioGroup
        legend="How amounts are written in your documents"
        choices={DECIMAL_CHOICES}
        value={value.decimalSeparator}
        disabled={!isOwner || saving}
        onChange={(decimalSeparator) => change({ decimalSeparator })}
      />

      <p className={styles.note}>Changes apply to documents processed from now on.</p>

      {isOwner ? (
        <div className={styles.actions}>
          <Button onClick={save} loading={saving} disabled={!dirty} size="sm">Save</Button>
        </div>
      ) : (
        <p className={styles.note}>Only the workspace owner can change these.</p>
      )}
    </div>
  )
}
