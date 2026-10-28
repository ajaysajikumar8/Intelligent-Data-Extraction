/**
 * useTemplateRows.ts — Load one page of a template's extractions as table rows.
 *
 * Re-fetches when the template, paging or filters change (or `reloadKey` is bumped).
 * A slow earlier response never overwrites a newer one, and rows of a previously
 * selected template are never shown under the new template's columns.
 */

import { useEffect, useState } from 'react'
import { templates } from '../lib/api'
import type { ExtractionStatus, TemplateRowsQuery, TemplateRowsResponse } from '../lib/types'

interface RowsState {
  templateId: string
  data: TemplateRowsResponse | null
  error: string | null
  loading: boolean
}

export function useTemplateRows(templateId: string, query: TemplateRowsQuery, reloadKey = 0) {
  const [state, setState] = useState<RowsState>({ templateId, data: null, error: null, loading: !!templateId })
  const { skip, limit, lineItems } = query
  const statusKey = (query.status ?? []).join(',')

  useEffect(() => {
    if (!templateId) return
    let cancelled = false
    setState((s) => ({ ...s, templateId, loading: true, error: null }))
    templates
      .rows(templateId, {
        skip,
        limit,
        lineItems,
        status: statusKey ? (statusKey.split(',') as ExtractionStatus[]) : undefined,
      })
      .then((data) => { if (!cancelled) setState({ templateId, data, error: null, loading: false }) })
      .catch((e: unknown) => {
        if (!cancelled) {
          setState({ templateId, data: null, error: e instanceof Error ? e.message : 'Could not load results', loading: false })
        }
      })
    return () => { cancelled = true }
  }, [templateId, skip, limit, lineItems, statusKey, reloadKey])

  const current = state.templateId === templateId
  return {
    data: current ? state.data : null,
    error: current ? state.error : null,
    loading: !!templateId && (!current || state.loading),
  }
}
