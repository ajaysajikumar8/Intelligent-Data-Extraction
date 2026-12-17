import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { ChevronDown, ChevronUp, Download, Table2 } from 'lucide-react'
import toast from 'react-hot-toast'
import { logs as logsApi, templates as templatesApi } from '../lib/api'
import { formatValue, isPlainRecord, type ValueType } from '../lib/format'
import type { DocumentLogDetailResponse, ExtractionStatus, TableColumn, TableRow, TemplateResponse } from '../lib/types'
import { useTemplateRows } from '../hooks/useTemplateRows'
import { DocumentSideBySide } from '../components/DocumentSideBySide'
import { ValueTable } from '../components/ExtractedFields'
import { StatusBadge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { Drawer } from '../components/ui/Drawer'
import { SkeletonRow } from '../components/ui/Skeleton'
import styles from './Results.module.css'

const PAGE_SIZE = 50
const TEMPLATE_KEY = 'ide:results-template'

type StatusFilter = 'all' | 'NEEDS_REVIEW' | 'SUCCESS'
type LineItems = 'collapse' | 'expand'

const FILTERS: { value: StatusFilter; label: string }[] = [
  { value: 'all', label: 'All results' },
  { value: 'NEEDS_REVIEW', label: 'Needs review' },
  { value: 'SUCCESS', label: 'Done' },
]

function rememberTemplate(id: string) {
  try { localStorage.setItem(TEMPLATE_KEY, id) } catch { /* convenience only */ }
}

function recalledTemplate(): string {
  try { return localStorage.getItem(TEMPLATE_KEY) ?? '' } catch { return '' }
}

const isNumeric = (type: ValueType) => type === 'number' || type === 'money'
const errorMessage = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback)

interface CellProps {
  value: unknown
  type: ValueType
  expanded: boolean
  onToggle: () => void
}

function Cell({ value, type, expanded, onToggle }: CellProps) {
  if (type === 'list' && Array.isArray(value) && value.length > 0) {
    const rows = value.filter(isPlainRecord)
    return (
      <div className={styles.listCell} onClick={(e) => e.stopPropagation()}>
        <button type="button" className={styles.listBtn} onClick={onToggle} aria-expanded={expanded}>
          {value.length} {value.length === 1 ? 'item' : 'items'}
          {expanded ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
        </button>
        {expanded && (rows.length === value.length
          ? <ValueTable rows={rows} />
          : <span>{value.map((v) => formatValue(v)).join(', ')}</span>)}
      </div>
    )
  }
  const text = Array.isArray(value) ? (value.length ? JSON.stringify(value) : null) : formatValue(value, type)
  return text === null ? <span className={styles.muted}>—</span> : <>{text}</>
}

export function Results() {
  const [templateList, setTemplateList] = useState<TemplateResponse[] | null>(null)
  const [templateId, setTemplateId] = useState('')
  const [filter, setFilter] = useState<StatusFilter>('all')
  const [lineItems, setLineItems] = useState<LineItems>('collapse')
  const [skip, setSkip] = useState(0)
  const [reloadKey, setReloadKey] = useState(0)
  const [openLists, setOpenLists] = useState<Record<string, boolean>>({})
  const [downloading, setDownloading] = useState(false)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<DocumentLogDetailResponse | null>(null)

  useEffect(() => {
    templatesApi.list()
      .then((list) => {
        const active = list.filter((t) => t.isActive)
        setTemplateList(active)
        const remembered = recalledTemplate()
        setTemplateId(active.find((t) => t.id === remembered)?.id ?? active[0]?.id ?? '')
      })
      .catch((e: unknown) => { toast.error(errorMessage(e, 'Could not load templates')); setTemplateList([]) })
  }, [])

  const template = templateList?.find((t) => t.id === templateId)
  const status = useMemo<ExtractionStatus[] | undefined>(() => (filter === 'all' ? undefined : [filter]), [filter])
  const { data, loading, error } = useTemplateRows(templateId, { skip, limit: PAGE_SIZE, status, lineItems }, reloadKey)

  const columns: TableColumn[] = data?.columns ?? []
  const rows: TableRow[] = data?.rows ?? []
  const total = data?.total ?? 0
  const hasLineItems = columns.some((c) => c.type === 'list' || c.key.includes('.'))

  // Fetch the opened document for the drawer.
  useEffect(() => {
    if (!selectedId) return
    let cancelled = false
    setDetail(null)
    logsApi.get(selectedId)
      .then((d) => { if (!cancelled) setDetail(d) })
      .catch((e: unknown) => {
        if (cancelled) return
        toast.error(errorMessage(e, 'Could not load the document'))
        setSelectedId(null)
      })
    return () => { cancelled = true }
  }, [selectedId])

  const resetPaging = () => { setSkip(0); setOpenLists({}) }

  const handleDownload = async () => {
    if (!template) return
    setDownloading(true)
    try {
      await templatesApi.exportXlsx(template.id, `${template.name.replace(/[\\/:*?"<>|]+/g, '-')}.xlsx`, { status, lineItems })
    } catch (e) {
      toast.error(errorMessage(e, 'Download failed'))
    } finally {
      setDownloading(false)
    }
  }

  const handleReviewSaved = useCallback((updated: DocumentLogDetailResponse) => {
    setDetail(updated)
    setReloadKey((k) => k + 1)
  }, [])

  const noTemplates = templateList !== null && templateList.length === 0

  return (
    <div className={styles.page}>
      <div className={styles.header}>
        <div>
          <h1 className={styles.title}>Results</h1>
          <p className={styles.sub}>Everything extracted for a template, as a table you can review and download.</p>
        </div>
        <Button variant="secondary" size="sm" onClick={handleDownload} loading={downloading} disabled={!template || total === 0}>
          <Download size={14} /> Download Excel
        </Button>
      </div>

      {noTemplates ? (
        <div className={styles.emptyCard}>
          <Table2 size={28} aria-hidden="true" />
          <p className={styles.emptyTitle}>No active templates yet</p>
          <p className={styles.emptyText}>Results are grouped by template. <Link to="/templates">Create a template</Link> to get started.</p>
        </div>
      ) : (
        <>
          <div className={styles.controls}>
            <select
              className={styles.select}
              value={templateId}
              onChange={(e) => { setTemplateId(e.target.value); rememberTemplate(e.target.value); resetPaging() }}
              aria-label="Template"
              disabled={!templateList}
            >
              {templateList?.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </select>

            <div className={styles.chips} role="group" aria-label="Filter by status">
              {FILTERS.map((f) => (
                <button
                  key={f.value}
                  type="button"
                  className={[styles.chip, filter === f.value ? styles.chipActive : ''].filter(Boolean).join(' ')}
                  aria-pressed={filter === f.value}
                  onClick={() => { setFilter(f.value); resetPaging() }}
                >
                  {f.label}
                </button>
              ))}
            </div>

            {(hasLineItems || lineItems === 'expand') && (
              <div className={styles.segmented} role="group" aria-label="Row layout">
                {([['collapse', 'One row per document'], ['expand', 'One row per line item']] as const).map(([value, label]) => (
                  <button
                    key={value}
                    type="button"
                    className={[styles.segment, lineItems === value ? styles.segmentActive : ''].filter(Boolean).join(' ')}
                    aria-pressed={lineItems === value}
                    onClick={() => { setLineItems(value); resetPaging() }}
                  >
                    {label}
                  </button>
                ))}
              </div>
            )}
          </div>

          {error && <div className={styles.error} role="alert">{error}</div>}

          <div className={[styles.tableWrap, loading && data ? styles.refreshing : ''].filter(Boolean).join(' ')}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th>Document</th>
                  {columns.map((c) => (
                    <th key={c.key} className={isNumeric(c.type) ? styles.num : undefined}>{c.label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {!data && (loading || !templateList)
                  ? Array.from({ length: 6 }).map((_, i) => <SkeletonRow key={i} cols={5} />)
                  : rows.length === 0
                    ? (
                      <tr>
                        <td colSpan={columns.length + 1} className={styles.empty}>
                          {filter === 'all'
                            ? <>Results appear here once documents are processed. <Link to="/submit">Submit a document</Link> to get started.</>
                            : 'No documents match this filter.'}
                        </td>
                      </tr>
                    )
                    : rows.map((row, i) => {
                      const rowKey = `${row.documentId}:${i}`
                      return (
                        <tr key={rowKey} className={styles.row} onClick={() => setSelectedId(row.documentId)}>
                          <td className={styles.docCell}>
                            <button
                              type="button"
                              className={styles.docBtn}
                              onClick={(e) => { e.stopPropagation(); setSelectedId(row.documentId) }}
                            >
                              {row.fileName ?? 'Pasted text'}
                            </button>
                            <span className={styles.docMeta}>
                              <StatusBadge status={row.status} />
                              <span className={styles.date}>
                                {new Date(row.createdAt).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}
                              </span>
                            </span>
                          </td>
                          {columns.map((c) => (
                            <td key={c.key} data-label={c.label} className={isNumeric(c.type) ? styles.num : undefined}>
                              <Cell
                                value={row.values[c.key]}
                                type={c.type}
                                expanded={!!openLists[`${rowKey}|${c.key}`]}
                                onToggle={() => setOpenLists((s) => ({ ...s, [`${rowKey}|${c.key}`]: !s[`${rowKey}|${c.key}`] }))}
                              />
                            </td>
                          ))}
                        </tr>
                      )
                    })}
              </tbody>
            </table>
          </div>

          {total > 0 && (
            <div className={styles.pagination}>
              <button className={styles.pageBtn} onClick={() => { setSkip(Math.max(0, skip - PAGE_SIZE)); setOpenLists({}) }} disabled={skip === 0}>
                ← Previous
              </button>
              <span className={styles.pageInfo}>
                Documents {skip + 1}–{Math.min(skip + PAGE_SIZE, total)} of {total}
              </span>
              <button className={styles.pageBtn} onClick={() => { setSkip(skip + PAGE_SIZE); setOpenLists({}) }} disabled={skip + PAGE_SIZE >= total}>
                Next →
              </button>
            </div>
          )}
        </>
      )}

      <Drawer isOpen={!!selectedId} onClose={() => setSelectedId(null)} title={detail?.fileName ?? 'Document'}>
        {!detail ? (
          <p className={styles.drawerLoading}>Loading document…</p>
        ) : (
          <div className={styles.drawerBody}>
            <div className={styles.docMeta}>
              <StatusBadge status={detail.status} />
              <span className={styles.date}>{new Date(detail.createdAt).toLocaleString()}</span>
            </div>
            <DocumentSideBySide
              log={detail}
              schema={template?.schema ?? null}
              onReviewSaved={handleReviewSaved}
              onLogChange={setDetail}
            />
          </div>
        )}
      </Drawer>
    </div>
  )
}
