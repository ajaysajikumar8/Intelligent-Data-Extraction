import { useCallback, useState } from 'react'
import {
  checkId,
  deriveRemember,
  parseCheckPath,
  readDraftValue,
  sameValue,
  writeDraftValue,
  type RememberHint,
} from '../lib/checks'
import type { DateFormat, DocumentCheck } from '../lib/types'

interface Options {
  drafts: Record<string, string>
  /** Replace one field's draft text. */
  setDraft: (key: string, value: string) => void
  dateFormat: DateFormat
}

/**
 * Review-screen state for one-click check options: which option the reviewer picked for each
 * check, and whether to remember the answer as a workspace preference. A pick only counts while
 * the field still holds that value, so editing it afterwards cancels the "remember" offer.
 */
export function useCheckChoices({ drafts, setDraft, dateFormat }: Options) {
  const [picked, setPicked] = useState<Record<string, unknown>>({})
  const [declined, setDeclined] = useState<Record<string, boolean>>({})

  /** Whether the draft can take an option for this check (a list row must still exist). */
  const canApply = useCallback((check: DocumentCheck, option: unknown): boolean => {
    const path = parseCheckPath(check.field)
    return !!path && writeDraftValue(drafts[path.field] ?? '', path, option) !== null
  }, [drafts])

  const pick = useCallback((check: DocumentCheck, option: unknown) => {
    const path = parseCheckPath(check.field)
    if (!path) return
    const next = writeDraftValue(drafts[path.field] ?? '', path, option)
    if (next === null) return
    setDraft(path.field, next)
    setPicked((p) => ({ ...p, [checkId(check)]: option }))
  }, [drafts, setDraft])

  const choiceFor = useCallback((check: DocumentCheck): { option: unknown; hint: RememberHint | null } | null => {
    const id = checkId(check)
    const path = parseCheckPath(check.field)
    if (!path || !(id in picked)) return null
    if (!sameValue(readDraftValue(drafts[path.field] ?? '', path), picked[id])) return null
    return { option: picked[id], hint: deriveRemember(check, picked[id], dateFormat) }
  }, [picked, drafts, dateFormat])

  const isRemembered = useCallback((check: DocumentCheck) => !declined[checkId(check)], [declined])

  const setRemembered = useCallback((check: DocumentCheck, value: boolean) => {
    setDeclined((d) => ({ ...d, [checkId(check)]: !value }))
  }, [])

  /** Preferences implied by the picks that are still in force and not declined. */
  const rememberedHints = useCallback((checks: DocumentCheck[]): RememberHint[] => {
    const hints: RememberHint[] = []
    for (const check of checks) {
      const hint = choiceFor(check)?.hint
      if (hint && isRemembered(check)) hints.push(hint)
    }
    return hints
  }, [choiceFor, isRemembered])

  const reset = useCallback(() => { setPicked({}); setDeclined({}) }, [])

  return { canApply, pick, choiceFor, isRemembered, setRemembered, rememberedHints, reset }
}
