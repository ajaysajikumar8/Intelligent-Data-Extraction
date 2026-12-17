import { useRef, useState } from 'react'
import { FileText, Sparkles, Upload, X } from 'lucide-react'
import { templates as tmplApi } from '../lib/api'
import { ACCEPTED_EXTENSIONS, MAX_FILE_BYTES, trialLimit } from '../lib/batch'
import type { TemplateSuggestion } from '../lib/types'
import { useWorkspace } from '../hooks/useWorkspace'
import { Button } from './ui/Button'
import { Textarea } from './ui/Input'
import { Modal } from './ui/Modal'
import styles from './SuggestFromSample.module.css'

interface Props {
  open: boolean
  onClose: () => void
  /** Called with the proposal; the caller opens it in the field builder. Nothing is saved yet. */
  onSuggested: (suggestion: TemplateSuggestion) => void
}

function fileProblem(file: File): string | null {
  const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
  if (!ACCEPTED_EXTENSIONS.includes(ext)) return 'Use a PDF, PNG, JPEG or WEBP file.'
  if (file.size > MAX_FILE_BYTES) return 'This file is larger than 20 MB.'
  return null
}

/** "Start from a sample document" (ADR 019): the AI proposes fields, the user edits and saves them. */
export function SuggestFromSample({ open, onClose, onSuggested }: Props) {
  const workspace = useWorkspace()
  const credits = trialLimit(workspace)
  const fileRef = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [text, setText] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const reset = () => { setFile(null); setText(''); setError('') }
  const close = () => { if (!loading) { reset(); onClose() } }

  const pick = (picked: File | undefined) => {
    if (!picked) return
    const problem = fileProblem(picked)
    setError(problem ?? '')
    setFile(problem ? null : picked)
  }

  const submit = async () => {
    if (!file && !text.trim()) { setError('Add a sample file or paste its text.'); return }
    setLoading(true)
    setError('')
    try {
      const suggestion = await tmplApi.suggest({ file: file ?? undefined, rawInput: text.trim() || undefined })
      reset()
      onSuggested(suggestion)
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Could not suggest fields. Please try again.')
    } finally {
      setLoading(false)
    }
  }

  const noCredits = credits === 0
  return (
    <Modal
      open={open}
      onClose={close}
      title="Start from a sample document"
      footer={
        <>
          <Button variant="secondary" onClick={close} disabled={loading}>Cancel</Button>
          <Button onClick={submit} loading={loading} disabled={noCredits}>
            <Sparkles size={14} /> Suggest fields
          </Button>
        </>
      }
    >
      <div className={styles.body}>
        <p className={styles.lead}>
          Add one typical document. We'll suggest the fields to capture, and you can change any of them before saving.
        </p>

        {file ? (
          <div className={styles.fileCard}>
            <FileText size={18} aria-hidden="true" />
            <span className={styles.fileName}>{file.name}</span>
            <button type="button" className={styles.remove} onClick={() => setFile(null)} aria-label="Remove file" disabled={loading}>
              <X size={16} />
            </button>
          </div>
        ) : (
          <button
            type="button"
            className={styles.dropzone}
            onClick={() => fileRef.current?.click()}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => { e.preventDefault(); pick(e.dataTransfer.files[0]) }}
          >
            <Upload size={20} aria-hidden="true" />
            <span className={styles.dropText}>Drop a file or click to browse</span>
            <span className={styles.dropHint}>PDF, PNG, JPEG, WEBP · Max 20 MB</span>
          </button>
        )}
        <input
          ref={fileRef}
          type="file"
          accept={ACCEPTED_EXTENSIONS.join(',')}
          hidden
          onChange={(e) => { pick(e.target.files?.[0]); e.target.value = '' }}
        />

        <Textarea
          label="Or paste the text (optional)"
          id="sample-text"
          value={text}
          onChange={(e) => { setText(e.target.value); setError('') }}
          placeholder="e.g. the body of an order email"
          style={{ minHeight: 110 }}
        />

        {error && <p className={styles.error} role="alert">{error}</p>}

        <p className={styles.note}>
          {noCredits
            ? 'You have no free extractions left. Add your Gemini API key in Settings to use this.'
            : credits !== null
              ? `${credits === 1 ? 'Uses your last free extraction' : `Uses 1 of your ${credits} free extractions`} (given back if no suggestion comes back). `
              : ''}
          {!noCredits && 'Your sample is not saved.'}
        </p>
      </div>
    </Modal>
  )
}
