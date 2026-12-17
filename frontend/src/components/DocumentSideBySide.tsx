import { useState, type ReactNode } from 'react'
import { Clock, Code2, ExternalLink, FileText, Trash2 } from 'lucide-react'
import toast from 'react-hot-toast'
import { logs } from '../lib/api'
import { isPlainRecord } from '../lib/format'
import { describeExpiry, formatDate } from '../lib/originals'
import { isInFlight } from '../lib/status'
import { useMediaQuery } from '../hooks/useMediaQuery'
import { useOriginalFile } from '../hooks/useOriginalFile'
import type { DocumentLogDetailResponse } from '../lib/types'
import { ExtractedFields } from './ExtractedFields'
import { ReviewForm } from './ReviewForm'
import { Button } from './ui/Button'
import { Modal } from './ui/Modal'
import styles from './DocumentSideBySide.module.css'

/** "Show raw JSON" toggle: the raw extraction stays one click away wherever fields are shown. */
export function RawJsonToggle({ value, defaultOpen = false }: { value: unknown; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className={styles.raw}>
      <Button variant="ghost" size="sm" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        <Code2 size={14} /> {open ? 'Hide raw JSON' : 'Show raw JSON'}
      </Button>
      {open && <pre className={styles.json}>{JSON.stringify(value, null, 2)}</pre>}
    </div>
  )
}

const NARROW_SCREEN = '(max-width: 640px)'

function OpenInNewTab({ url, download }: { url: string; download?: string }) {
  return (
    <a
      className={styles.linkBtn}
      href={url}
      target="_blank"
      rel="noopener noreferrer"
      download={download}
    >
      <ExternalLink size={14} aria-hidden="true" /> {download ? 'Download' : 'Open in new tab'}
    </a>
  )
}

/** The preview of an uploaded file: image, inline PDF (desktop), or a file card. */
function FilePreview({ log }: { log: DocumentLogDetailResponse }) {
  const { url, mimeType, loading, deleted, error } = useOriginalFile(log)
  const narrow = useMediaQuery(NARROW_SCREEN)
  const name = log.fileName ?? 'Original document'

  if (deleted) return <p className={styles.note}>The original was deleted — extracted values are kept.</p>
  if (loading) return <div className={styles.skeleton} role="status" aria-label="Loading the original" />
  if (error || !url) return <p className={styles.note}>Could not load the original. {error}</p>

  if (mimeType?.startsWith('image/')) {
    return (
      <a className={styles.imageLink} href={url} target="_blank" rel="noopener noreferrer" title="Open full size in a new tab">
        <img className={styles.image} src={url} alt={`Original: ${name}`} />
      </a>
    )
  }

  if (mimeType === 'application/pdf' && !narrow) {
    return (
      <div className={styles.pdf}>
        {/* Not sandboxed on purpose: Chrome refuses to render PDFs in sandboxed frames. The blob URL is ours alone. */}
        <iframe className={styles.pdfFrame} src={url} title={`Original: ${name}`} />
        <OpenInNewTab url={url} />
      </div>
    )
  }

  // Phones don't render inline PDFs; other types (e.g. spreadsheets) can only be downloaded.
  const previewable = mimeType === 'application/pdf'
  return (
    <div className={styles.fileNote}>
      <p className={styles.fileName}><FileText size={14} aria-hidden="true" /> {name}</p>
      <OpenInNewTab url={url} download={previewable ? undefined : name} />
    </div>
  )
}

function OriginalBody({ log }: { log: DocumentLogDetailResponse }) {
  if (log.originalDeletedAt) {
    return (
      <p className={styles.note}>
        Original deleted on {formatDate(log.originalDeletedAt)} — extracted values are kept.
      </p>
    )
  }
  if (log.hasFile) {
    return (
      <>
        {log.fileName && !log.rawInput && <p className={styles.fileName}><FileText size={14} aria-hidden="true" /> {log.fileName}</p>}
        <FilePreview log={log} />
        {log.rawInput && <pre className={styles.original}>{log.rawInput}</pre>}
      </>
    )
  }
  if (log.rawInput) {
    return (
      <>
        {log.fileName && <p className={styles.fileName}><FileText size={14} aria-hidden="true" /> {log.fileName}</p>}
        <pre className={styles.original}>{log.rawInput}</pre>
      </>
    )
  }
  if (log.fileName) {
    return (
      <div className={styles.fileNote}>
        <p className={styles.fileName}><FileText size={14} aria-hidden="true" /> {log.fileName}</p>
        <p className={styles.note}>The original file wasn&apos;t stored for this document.</p>
      </div>
    )
  }
  return <p className={styles.note}>No original content was stored for this document.</p>
}

/** Confirm-then-delete the stored original now; extracted data stays. */
function DiscardOriginal({ log, onDiscarded }: { log: DocumentLogDetailResponse; onDiscarded: (l: DocumentLogDetailResponse) => void }) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)

  const discard = async () => {
    setBusy(true)
    try {
      onDiscarded(await logs.discardOriginal(log.id))
      setOpen(false)
      toast.success('Original deleted. Extracted values are kept.')
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not delete the original')
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <Button variant="ghost" size="sm" className={styles.discardBtn} onClick={() => setOpen(true)}>
        <Trash2 size={14} /> Discard original
      </Button>
      <Modal
        open={open}
        onClose={() => { if (!busy) setOpen(false) }}
        title="Discard the original?"
        size="sm"
        footer={
          <>
            <Button variant="secondary" size="sm" disabled={busy} onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="danger" size="sm" loading={busy} onClick={discard}>Discard original</Button>
          </>
        }
      >
        <p className={styles.note}>
          The uploaded file or pasted text is deleted now and can&apos;t be restored. Extracted values, checks and
          corrections are kept, but this document can no longer be retried.
        </p>
      </Modal>
    </>
  )
}

function OriginalPane({ log, onLogChange }: { log: DocumentLogDetailResponse; onLogChange?: (l: DocumentLogDetailResponse) => void }) {
  const expiry = describeExpiry(log)
  const hasOriginal = !log.originalDeletedAt && (log.hasFile || !!log.rawInput)
  const canDiscard = !!onLogChange && hasOriginal && !isInFlight(log.status)

  return (
    <>
      {expiry && (
        <p className={[styles.expiry, expiry.urgent ? styles.expiryUrgent : ''].filter(Boolean).join(' ')} role="status">
          <Clock size={13} aria-hidden="true" /> {expiry.text}
        </p>
      )}
      <OriginalBody log={log} />
      {canDiscard && <DiscardOriginal log={log} onDiscarded={onLogChange} />}
    </>
  )
}

interface DocumentSideBySideProps {
  log: DocumentLogDetailResponse
  /** Extraction schema of the matched template (field order, types), if loaded. */
  schema: Record<string, unknown> | null
  /** When set, a NEEDS_REVIEW document shows the review form instead of read-only fields. */
  onReviewSaved?: (updated: DocumentLogDetailResponse) => void
  /** When set, a finished document with a stored original offers "Discard original"; receives the updated document. */
  onLogChange?: (updated: DocumentLogDetailResponse) => void
  /** Replaces the default "Extracted" content, e.g. a failure explanation when nothing was extracted. */
  children?: ReactNode
}

/** The original input next to what was extracted from it. Stacks on narrow containers. */
export function DocumentSideBySide({ log, schema, onReviewSaved, onLogChange, children }: DocumentSideBySideProps) {
  const extracted = isPlainRecord(log.extractedJson) ? log.extractedJson : null

  let right: ReactNode
  if (children) right = children
  else if (extracted && log.status === 'NEEDS_REVIEW' && onReviewSaved) {
    right = <ReviewForm key={log.id} log={log} schema={schema} onSaved={onReviewSaved} />
  } else if (extracted) {
    right = <ExtractedFields extracted={extracted} schema={schema} scores={log.confidenceScores} checks={log.checks} />
  } else if (log.extractedJson) {
    right = <pre className={styles.json}>{JSON.stringify(log.extractedJson, null, 2)}</pre>
  } else {
    right = <p className={styles.note}>No data extracted.</p>
  }

  return (
    <div className={styles.root}>
      <div className={styles.panes}>
        <section className={styles.pane} aria-label="Original">
          <h4 className={styles.heading}>Original</h4>
          <OriginalPane log={log} onLogChange={onLogChange} />
        </section>
        <section className={styles.pane} aria-label="Extracted">
          <h4 className={styles.heading}>Extracted</h4>
          {right}
        </section>
      </div>
      {log.extractedJson && !children && <RawJsonToggle value={log.extractedJson} />}
    </div>
  )
}
