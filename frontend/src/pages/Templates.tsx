import { useEffect, useMemo, useRef, useState } from 'react'
import { Layers, Pencil, Plus, Trash2, Copy, BookOpen, Check, Sparkles } from 'lucide-react'
import toast from 'react-hot-toast'
import { templates as tmplApi } from '../lib/api'
import type { LibraryTemplateResponse, TemplateCreate, TemplateResponse, TemplateSuggestion, TemplateUpdate } from '../lib/types'
import { Button } from '../components/ui/Button'
import { Input, Textarea } from '../components/ui/Input'
import { FieldBuilder } from '../components/FieldBuilder'
import { SuggestFromSample } from '../components/SuggestFromSample'
import { emptyRow, rowsToSchema, schemaToRows, validateRows, type FieldRow } from '../lib/fieldSpec'
import { Badge } from '../components/ui/Badge'
import { Modal } from '../components/ui/Modal'
import { Skeleton } from '../components/ui/Skeleton'
import styles from './Templates.module.css'

function parseSchema(raw: string): Record<string, unknown> | null {
  try { return JSON.parse(raw) } catch { return null }
}

/** A JSON object (not an array, string or number) that the Fields tab can read. */
function parseSchemaObject(raw: string): Record<string, unknown> | null {
  const parsed: unknown = parseSchema(raw)
  return typeof parsed === 'object' && parsed !== null && !Array.isArray(parsed) ? (parsed as Record<string, unknown>) : null
}

const PREVIEW_FIELDS = 4

export function Templates() {
  const [activeTab, setActiveTab] = useState<'my' | 'library'>('my')
  const [list, setList] = useState<TemplateResponse[]>([])
  const [libraryList, setLibraryList] = useState<LibraryTemplateResponse[]>([])
  const [loading, setLoading] = useState(true)
  
  const [modalOpen, setModalOpen] = useState(false)
  const [editing, setEditing] = useState<TemplateResponse | null>(null)
  const [saving, setSaving] = useState(false)
  const [form, setForm] = useState({ name: '', description: '', schema: '{\n  \n}' })
  const [schemaError, setSchemaError] = useState('')
  const [schemaTab, setSchemaTab] = useState<'fields' | 'json'>('fields')
  const [rows, setRows] = useState<FieldRow[]>([])
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const [sampleOpen, setSampleOpen] = useState(false)
  // The builder holds an unsaved AI proposal: say so until it is saved or closed.
  const [fromSample, setFromSample] = useState(false)
  const landedOnce = useRef(false)

  const [addingSlug, setAddingSlug] = useState<string | null>(null)
  const [highlightId, setHighlightId] = useState<string | null>(null)
  const highlightRef = useRef<HTMLDivElement>(null)

  // Library templates the workspace already has a copy of (matched by name).
  const addedCounts = useMemo(() => {
    const counts = new Map<string, number>()
    list.forEach((t) => counts.set(t.name, (counts.get(t.name) ?? 0) + 1))
    return counts
  }, [list])

  // First field labels of each library template, shown as a preview on its card.
  const libraryPreviews = useMemo(() => {
    const previews = new Map<string, string[]>()
    libraryList.forEach((t) => previews.set(t.slug, schemaToRows(t.schema).slice(0, PREVIEW_FIELDS).map((r) => r.label)))
    return previews
  }, [libraryList])

  // `silent` refreshes in place without flashing the skeleton grid.
  const load = (silent = false) => {
    if (!silent) setLoading(true)
    return Promise.all([tmplApi.list({ includeInactive: true }), tmplApi.getLibrary()])
      .then(([myTemplates, libTemplates]) => {
        setList(myTemplates)
        setLibraryList(libTemplates)
        // New workspaces land on the ready-made templates first.
        if (!landedOnce.current) {
          landedOnce.current = true
          if (myTemplates.length === 0) setActiveTab('library')
        }
      })
      .finally(() => setLoading(false))
  }

  useEffect(() => { load() }, [])

  // Bring a freshly added template into view, then drop the highlight.
  useEffect(() => {
    if (!highlightId || activeTab !== 'my') return
    highlightRef.current?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    const timer = setTimeout(() => setHighlightId(null), 2500)
    return () => clearTimeout(timer)
  }, [highlightId, activeTab, list])

  const openCreate = () => {
    setEditing(null)
    setForm({ name: '', description: '', schema: '{\n  \n}' })
    setRows([emptyRow()])
    resetSchemaUi()
    setFromSample(false)
    setModalOpen(true)
  }

  const openSuggestion = (s: TemplateSuggestion) => {
    setSampleOpen(false)
    setEditing(null)
    setForm({ name: s.name, description: s.description ?? '', schema: JSON.stringify(s.schema, null, 2) })
    setRows(schemaToRows(s.schema))
    resetSchemaUi()
    setFromSample(true)
    setModalOpen(true)
  }

  const openEdit = (t: TemplateResponse) => {
    setEditing(t)
    setForm({ name: t.name, description: t.description ?? '', schema: JSON.stringify(t.schema, null, 2) })
    setRows(schemaToRows(t.schema))
    resetSchemaUi()
    setFromSample(false)
    setModalOpen(true)
  }

  const resetSchemaUi = () => {
    setSchemaTab('fields')
    setSchemaError('')
    setFieldErrors({})
  }

  const changeRows = (next: FieldRow[]) => {
    setRows(next)
    setFieldErrors({})
  }

  const switchTab = (tab: 'fields' | 'json') => {
    if (tab === schemaTab) return
    if (tab === 'json') {
      // Skip untouched blank rows so they don't serialise as an empty key.
      const schema = rowsToSchema(rows.filter((r) => r.key || r.label))
      setForm((f) => ({ ...f, schema: JSON.stringify(schema, null, 2) }))
      setFieldErrors({})
    } else {
      const parsed = parseSchemaObject(form.schema)
      if (!parsed) { setSchemaError('Invalid JSON schema.'); return }
      setRows(schemaToRows(parsed))
      setSchemaError('')
    }
    setSchemaTab(tab)
  }

  const handleSave = async () => {
    let parsed: Record<string, unknown> | null
    if (schemaTab === 'fields') {
      const errors = validateRows(rows)
      if (Object.keys(errors).length > 0) { setFieldErrors(errors); return }
      parsed = rowsToSchema(rows)
    } else {
      parsed = parseSchema(form.schema)
    }
    if (!parsed) { setSchemaError('Invalid JSON schema.'); return }
    if (!form.name.trim()) { toast.error('Name is required.'); return }
    setSaving(true)
    try {
      if (editing) {
        const payload: TemplateUpdate = { name: form.name, description: form.description || undefined, schema: parsed }
        await tmplApi.update(editing.id, payload)
        toast.success('Template updated')
      } else {
        const payload: TemplateCreate = { name: form.name, description: form.description || undefined, schema: parsed }
        const created = await tmplApi.create(payload)
        toast.success('Template created')
        setModalOpen(false)
        // Show it where it now lives, even when created from the Library tab.
        await load(true)
        setActiveTab('my')
        setHighlightId(created.id)
        return
      }
      setModalOpen(false)
      load()
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : 'Save failed')
    } finally { setSaving(false) }
  }

  const handleToggle = async (t: TemplateResponse) => {
    try {
      await tmplApi.update(t.id, { isActive: !t.isActive })
      toast.success(t.isActive ? 'Template deactivated' : 'Template activated')
      load()
    } catch { toast.error('Update failed') }
  }

  const handleDelete = async (t: TemplateResponse) => {
    if (!confirm(`Delete "${t.name}"? This cannot be undone.`)) return
    try {
      await tmplApi.delete(t.id)
      toast.success('Template deleted')
      load()
    } catch { toast.error('Delete failed') }
  }

  const handleDuplicateLibrary = async (slug: string) => {
    if (addingSlug) return
    setAddingSlug(slug)
    try {
      const created = await tmplApi.duplicateFromLibrary(slug)
      await load(true)
      setHighlightId(created.id)
      setActiveTab('my')
      toast.success(`"${created.name}" added to My Templates`)
    } catch {
      toast.error('Failed to duplicate template')
    } finally {
      setAddingSlug(null)
    }
  }

  return (
    <div className={styles.page}>
      <div className={styles.header}>
        <div>
          <h1 className={styles.title}>Templates</h1>
          <p className={styles.sub}>Choose the fields you want pulled out of each document type.</p>
        </div>
        <div className={styles.headerActions}>
          <Button variant="secondary" onClick={() => setSampleOpen(true)}><Sparkles size={15} /> From a sample</Button>
          {activeTab === 'my' && (
            <Button onClick={openCreate}><Plus size={15} /> New template</Button>
          )}
        </div>
      </div>

      <div className={styles.tabs}>
        <button 
          className={`${styles.tab} ${activeTab === 'my' ? styles.active : ''}`}
          onClick={() => setActiveTab('my')}
        >
          My Templates
        </button>
        <button 
          className={`${styles.tab} ${activeTab === 'library' ? styles.active : ''}`}
          onClick={() => setActiveTab('library')}
        >
          Template Library
        </button>
      </div>

      {loading ? (
        <div className={styles.grid}>
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className={styles.card}>
              <Skeleton height={14} width="50%" />
              <Skeleton height={12} width="80%" />
              <Skeleton height={12} width="30%" />
            </div>
          ))}
        </div>
      ) : activeTab === 'my' ? (
        list.length === 0 ? (
          <div className={styles.empty}>
            <Layers size={40} style={{ color: 'var(--color-text-subtle)' }} />
            <p>No templates yet. Start from one of your documents, create one yourself, or add one from the library.</p>
            <div className={styles.emptyActions}>
              <Button onClick={() => setSampleOpen(true)}><Sparkles size={14} /> Start from a sample document</Button>
              <Button variant="secondary" onClick={openCreate}><Plus size={14} /> Create template</Button>
              <Button variant="secondary" onClick={() => setActiveTab('library')}><BookOpen size={14} /> Browse library</Button>
            </div>
          </div>
        ) : (
          <div className={styles.grid}>
            {list.map((t) => (
              <div
                key={t.id}
                ref={t.id === highlightId ? highlightRef : undefined}
                className={[styles.card, !t.isActive ? styles.inactive : '', t.id === highlightId ? styles.highlight : ''].filter(Boolean).join(' ')}
              >
                <div className={styles.cardTop}>
                  <div className={styles.cardTitleRow}>
                    <span className={styles.cardName}>{t.name}</span>
                    <Badge variant={t.isActive ? 'success' : 'neutral'} dot={false}>
                      {t.isActive ? 'Active' : 'Inactive'}
                    </Badge>
                  </div>
                  {t.description && <p className={styles.cardDesc}>{t.description}</p>}
                </div>
                <div className={styles.cardMeta}>
                  <span>{t.fieldCount} fields</span>
                  <span>v{t.version}</span>
                  <span>{new Date(t.updatedAt).toLocaleDateString()}</span>
                </div>
                <div className={styles.cardActions}>
                  <Button variant="ghost" size="sm" onClick={() => openEdit(t)}>
                    <Pencil size={13} /> Edit
                  </Button>
                  <Button variant="ghost" size="sm" onClick={() => handleToggle(t)}>
                    {t.isActive ? 'Deactivate' : 'Activate'}
                  </Button>
                  <Button variant="danger" size="sm" onClick={() => handleDelete(t)}>
                    <Trash2 size={13} />
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )
      ) : (
        <>
        {list.length === 0 && (
          <p className={styles.libraryHint}>
            Start from a ready-made template below,{' '}
            <button type="button" className={styles.linkBtn} onClick={() => setSampleOpen(true)}>from one of your documents</button>, or{' '}
            <button type="button" className={styles.linkBtn} onClick={openCreate}>from scratch</button>.
          </p>
        )}
        <div className={styles.grid}>
          {libraryList.map((t) => {
            const added = addedCounts.get(t.name) ?? 0
            return (
            <div key={t.slug} className={styles.card}>
              <div className={styles.cardTop}>
                <div className={styles.cardTitleRow}>
                  <span className={styles.cardName}>{t.name}</span>
                  <Badge variant="info" dot={false}>Pre-built</Badge>
                </div>
                {t.description && <p className={styles.cardDesc}>{t.description}</p>}
                <p className={styles.preview}>
                  {libraryPreviews.get(t.slug)?.join(' · ')}
                  {t.fieldCount > PREVIEW_FIELDS && ` · +${t.fieldCount - PREVIEW_FIELDS} more`}
                </p>
              </div>
              <div className={styles.cardMeta}>
                <span>{t.fieldCount} fields</span>
              </div>
              <div className={styles.cardActions}>
                <Button
                  variant="secondary"
                  size="sm"
                  loading={addingSlug === t.slug}
                  disabled={addingSlug !== null}
                  onClick={() => handleDuplicateLibrary(t.slug)}
                >
                  <Copy size={13} /> {added > 0 ? 'Add another copy' : 'Add to my templates'}
                </Button>
                {added > 0 && (
                  <span className={styles.added}><Check size={13} /> In your templates</span>
                )}
              </div>
            </div>
            )
          })}
        </div>
        </>
      )}

      <Modal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title={editing ? 'Edit template' : fromSample ? 'Suggested template' : 'New template'}
        size="lg"
        footer={
          <>
            <Button variant="secondary" onClick={() => setModalOpen(false)}>Cancel</Button>
            <Button loading={saving} onClick={handleSave}>
              {editing ? 'Save changes' : 'Create'}
            </Button>
          </>
        }
      >
        <div className={styles.modalForm}>
          <Input
            label="Name"
            id="tmpl-name"
            value={form.name}
            onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
            placeholder="Invoice Extractor"
            required
          />
          <Input
            label="Description (optional)"
            id="tmpl-desc"
            value={form.description}
            onChange={(e) => setForm((f) => ({ ...f, description: e.target.value }))}
            placeholder="Extracts key fields from invoice documents"
          />
          <div className={styles.schemaSection}>
            <div className={styles.modalTabs} role="tablist" aria-label="Schema editor">
              <button
                type="button"
                role="tab"
                id="tmpl-tab-fields"
                aria-selected={schemaTab === 'fields'}
                aria-controls="tmpl-panel"
                className={`${styles.modalTab} ${schemaTab === 'fields' ? styles.active : ''}`}
                onClick={() => switchTab('fields')}
              >
                Fields
              </button>
              <button
                type="button"
                role="tab"
                id="tmpl-tab-json"
                aria-selected={schemaTab === 'json'}
                aria-controls="tmpl-panel"
                className={`${styles.modalTab} ${schemaTab === 'json' ? styles.active : ''}`}
                onClick={() => switchTab('json')}
              >
                Advanced (JSON)
              </button>
            </div>
            <div id="tmpl-panel" role="tabpanel" aria-labelledby={`tmpl-tab-${schemaTab}`}>
              {schemaTab === 'fields' ? (
                <>
                  {editing && (
                    <p className={styles.preview}>Renaming a field changes its column name in exports and webhooks.</p>
                  )}
                  {fromSample && (
                    <p className={styles.suggestedNote} role="status">
                      <Sparkles size={14} aria-hidden="true" /> Suggested from your sample. Check each field, then create the template. Nothing is saved yet.
                    </p>
                  )}
                  <FieldBuilder rows={rows} onChange={changeRows} errors={fieldErrors} />
                </>
              ) : (
                <Textarea
                  label="JSON Schema"
                  id="tmpl-schema"
                  value={form.schema}
                  onChange={(e) => { setForm((f) => ({ ...f, schema: e.target.value })); setSchemaError('') }}
                  style={{ minHeight: 260, fontFamily: "'JetBrains Mono', monospace", fontSize: 'var(--text-sm)' }}
                  error={schemaError}
                  hint='Top-level keys become the extracted fields. E.g. {"invoice_number": "string", "total": "number"}'
                />
              )}
            </div>
          </div>
        </div>
      </Modal>

      <SuggestFromSample open={sampleOpen} onClose={() => setSampleOpen(false)} onSuggested={openSuggestion} />
    </div>
  )
}
