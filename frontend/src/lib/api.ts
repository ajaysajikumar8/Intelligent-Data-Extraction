/**
 * api.ts — Typed fetch client for the FastAPI backend.
 *
 * All API calls go through `request()`. It:
 *   - Reads the base URL from import.meta.env.VITE_API_BASE_URL
 *   - Injects the Authorization: Bearer <token> header automatically
 *   - Throws ApiError (with status + detail) on non-2xx responses
 *   - On 401 → clears session and redirects to /login
 */

import toast from 'react-hot-toast'
import { clearSession, getToken } from './auth'
import type {
  ActivityCategory,
  ActivityLogEntry,
  DocumentLogDetailResponse,
  DocumentLogResponse,
  ExpiringOriginal,
  ExtractionStatus,
  InboundSecretResponse,
  LibraryTemplateResponse,
  ReviewStats,
  Source,
  TemplateCreate,
  TemplateResponse,
  TemplateRowsQuery,
  TemplateRowsResponse,
  TemplateSuggestion,
  TemplateUpdate,
  TokenResponse,
  VerifyEmailResponse,
  WebhookCreate,
  WebhookDeliveryResponse,
  WebhookResponse,
  WebhookUpdate,
  WorkspaceMember,
  WorkspacePreferencesUpdate,
  WorkspaceResponse,
} from './types'

// ── Error class ────────────────────────────────────────────────────────────

export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: string,
    /** Validation (422) messages keyed by request field, e.g. { email: '...' }. */
    public fieldErrors: Record<string, string> = {},
  ) {
    super(detail)
    this.name = 'ApiError'
  }
}

let isRedirecting = false

// ── Core request ───────────────────────────────────────────────────────────

const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8005/api/v1'

async function request<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const response = await send(path, options)

  // 204 No Content
  if (response.status === 204) return undefined as T

  return response.json() as Promise<T>
}

/** Fetch a file (e.g. an export) with the same auth and error handling, and save it. */
async function download(path: string, filename: string): Promise<void> {
  const blob = await (await send(path)).blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

/** Send a request; throws ApiError on any non-2xx response. */
async function send(path: string, options: RequestInit = {}): Promise<Response> {
  const token = getToken()
  const headers = new Headers(options.headers)

  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  // Only set Content-Type for JSON — don't set it for FormData (browser handles boundary)
  if (!(options.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  const response = await fetch(`${BASE_URL}${path}`, { ...options, headers })

  if (response.status === 401) {
    if (!isRedirecting && window.location.pathname !== '/login') {
      isRedirecting = true
      toast.error('Session expired. Please log in again.', { duration: 3000 })
      setTimeout(() => {
        clearSession()
        window.location.href = '/login'
      }, 2000)
    }
    throw new ApiError(401, 'Session expired. Please log in again.')
  }

  if (!response.ok) {
    let detail = `HTTP ${response.status}`
    const fieldErrors: Record<string, string> = {}
    try {
      const body = await response.json() as {
        detail?: string | { msg: string; loc?: (string | number)[] }[] | { message?: string; errors?: { field?: string | number; message?: string }[] }
      }
      if (typeof body.detail === 'string') {
        detail = body.detail
      } else if (body.detail && !Array.isArray(body.detail)) {
        // e.g. POST /logs/{id}/correct: { message, errors: [{ field, message }] }
        detail = body.detail.message ?? detail
        for (const err of body.detail.errors ?? []) {
          if (err.field !== undefined && typeof err.message === 'string' && !(String(err.field) in fieldErrors)) {
            fieldErrors[String(err.field)] = err.message
          }
        }
      } else if (Array.isArray(body.detail)) {
        detail = body.detail.map((d) => d.msg).join(' ')
        for (const d of body.detail) {
          const field = d.loc?.[d.loc.length - 1]
          if (typeof field === 'string' && !(field in fieldErrors)) fieldErrors[field] = d.msg
        }
      }
    } catch {
      // ignore parse errors
    }
    throw new ApiError(response.status, detail, fieldErrors)
  }

  return response
}

// ── Auth endpoints ─────────────────────────────────────────────────────────

export const auth = {
  signup: (payload: {
    email: string
    password: string
    name?: string
    workspaceName?: string
  }) =>
    request<TokenResponse>('/auth/signup', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  login: (email: string, password: string) =>
    request<TokenResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),

  me: () => request<TokenResponse>('/auth/me'),

  verifyEmail: (token: string) =>
    request<VerifyEmailResponse>('/auth/verify-email', {
      method: 'POST',
      body: JSON.stringify({ token }),
    }),

  resendVerification: () =>
    request<{ status: 'sent' | 'already_verified' }>('/auth/resend-verification', {
      method: 'POST',
    }),
}

// ── Workspace endpoints ────────────────────────────────────────────────────

export const workspaces = {
  get: () => request<WorkspaceResponse>('/workspaces/current'),

  /** Document format preferences (owner only). Applies to documents processed from now on. */
  updatePreferences: (payload: WorkspacePreferencesUpdate) =>
    request<WorkspaceResponse>('/workspaces/current/preferences', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  update: (name: string) =>
    request<WorkspaceResponse>('/workspaces/current', {
      method: 'PUT',
      body: JSON.stringify({ name }),
    }),

  rotateApiKey: () =>
    request<{ apiKey: string; message: string }>('/workspaces/current/api-key/rotate', {
      method: 'POST',
    }),

  listMembers: () => request<WorkspaceMember[]>('/workspaces/current/members'),

  /** Validate and save a custom Gemini API key (BYOAK). Throws ApiError(422) if invalid. */
  saveGeminiKey: (apiKey: string) =>
    request<{ status: string; geminiApiKeySet: boolean }>('/workspaces/current/gemini-key', {
      method: 'PUT',
      body: JSON.stringify({ apiKey }),
    }),

  deleteGeminiKey: () =>
    request<WorkspaceResponse>('/workspaces/current/gemini-key', { method: 'DELETE' }),

  /** Toggle the Platform Key Fallback kill switch. Throws ApiError(403) on a free plan. */
  setPlatformFallback: (enabled: boolean) =>
    request<WorkspaceResponse>('/workspaces/current/platform-fallback', {
      method: 'PUT',
      body: JSON.stringify({ enabled }),
    }),
}

// ── Template endpoints ─────────────────────────────────────────────────────

export const templates = {
  getLibrary: () => request<LibraryTemplateResponse[]>('/templates/library'),

  duplicateFromLibrary: (slug: string) =>
    request<TemplateResponse>(`/templates/library/${slug}/duplicate`, { method: 'POST' }),

  /** Active templates by default; the Templates page also needs inactive ones so they can be reactivated. */
  list: (opts?: { includeInactive?: boolean }) =>
    request<TemplateResponse[]>(`/templates/${opts?.includeInactive ? '?include_inactive=true' : ''}`),

  get: (id: string) => request<TemplateResponse>(`/templates/${id}`),

  /** Propose fields from one sample (a file, pasted text or both). Stores nothing. */
  suggest: (sample: { file?: File; rawInput?: string }) => {
    const form = new FormData()
    if (sample.file) form.append('file', sample.file)
    if (sample.rawInput) form.append('rawInput', sample.rawInput)
    return request<TemplateSuggestion>('/templates/suggest', { method: 'POST', body: form })
  },

  create: (payload: TemplateCreate) =>
    request<TemplateResponse>('/templates/', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  update: (id: string, payload: TemplateUpdate) =>
    request<TemplateResponse>(`/templates/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  delete: (id: string) =>
    request<void>(`/templates/${id}`, { method: 'DELETE' }),

  /** Extractions of one template as a table (SUCCESS + NEEDS_REVIEW unless `status` is given). */
  rows: (id: string, opts: TemplateRowsQuery = {}) =>
    request<TemplateRowsResponse>(`/templates/${id}/rows${rowsQuery(opts)}`),

  exportXlsx: (id: string, filename: string, opts: Omit<TemplateRowsQuery, 'skip' | 'limit'> = {}) =>
    download(`/templates/${id}/export.xlsx${rowsQuery(opts)}`, filename),
}

function rowsQuery(opts: TemplateRowsQuery): string {
  const params = new URLSearchParams()
  if (opts.skip) params.set('skip', String(opts.skip))
  if (opts.limit) params.set('limit', String(opts.limit))
  if (opts.lineItems) params.set('lineItems', opts.lineItems)
  for (const s of opts.status ?? []) params.append('status', s)
  const qs = params.toString()
  return qs ? `?${qs}` : ''
}

// ── Ingest endpoints ───────────────────────────────────────────────────────

export const ingest = {
  /**
   * Submit a document for AI extraction.
   *
   * Accepts any combination of rawInput (text) and/or file.
   * At least one must be provided. When both are provided, Gemini
   * processes them together in a single multimodal call (hybrid mode).
   *
   * source identifies the ingestion channel:
   *   • 'MANUAL'  — human user on the dashboard (default)
   *   • 'API'     — developer calling with an API key
   *   • 'EMAIL'   — automated email forwarding pipeline
   *   • 'WEBHOOK' — inbound trigger from Zapier, Make.com, etc.
   */
  submit: (params: {
    rawInput?: string
    file?: File
    templateId?: string
    source?: Source
  }) => {
    const form = new FormData()
    if (params.rawInput) form.append('rawInput', params.rawInput)
    if (params.file) form.append('file', params.file)
    form.append('source', params.source ?? 'MANUAL')
    if (params.templateId) form.append('templateId', params.templateId)
    return request<DocumentLogResponse>('/ingest/', {
      method: 'POST',
      body: form,
    })
  },

  /** List document logs (paginated). */
  list: (params?: {
    skip?: number
    limit?: number
    status?: ExtractionStatus
    source?: Source
  }) => {
    const qs = new URLSearchParams()
    if (params?.skip !== undefined) qs.set('skip', String(params.skip))
    if (params?.limit !== undefined) qs.set('limit', String(params.limit))
    if (params?.status) qs.set('status', params.status)
    if (params?.source) qs.set('source', params.source)
    const query = qs.toString()
    return request<DocumentLogResponse[]>(`/ingest/${query ? `?${query}` : ''}`)
  },
}

// ── Webhooks ───────────────────────────────────────────────────────

export const webhooks = {
  /** List all outbound webhook endpoints for the workspace. */
  list: () => request<WebhookResponse[]>('/webhooks/'),

  /** Get a single outbound webhook by ID. */
  get: (id: string) => request<WebhookResponse>(`/webhooks/${id}`),

  /** Register a new outbound webhook endpoint. */
  create: (payload: WebhookCreate) =>
    request<WebhookResponse>('/webhooks/', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  /** Update a webhook's URL, description, filters, or active state. */
  update: (id: string, payload: WebhookUpdate) =>
    request<WebhookResponse>(`/webhooks/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  /** Delete a webhook and all its delivery history. */
  delete: (id: string) =>
    request<void>(`/webhooks/${id}`, { method: 'DELETE' }),

  /** Send a test ping to the webhook URL. */
  ping: (id: string) =>
    request<{ success: boolean; statusCode: number | null; responseBody: string; url: string }>(
      `/webhooks/${id}/ping`,
      { method: 'POST' },
    ),

  /** List the last 50 delivery attempts for a webhook. */
  deliveries: (id: string) =>
    request<WebhookDeliveryResponse[]>(`/webhooks/${id}/deliveries`),

  // ── Inbound URL management ─────────────────────────────────────────

  /** Get the workspace's inbound webhook URL. */
  getInboundUrl: () => request<InboundSecretResponse>('/webhooks/inbound'),

  /** Rotate the inbound secret, invalidating the old URL immediately. */
  rotateInboundSecret: () =>
    request<InboundSecretResponse>('/webhooks/inbound/rotate', { method: 'POST' }),
}

// ── Activity log ────────────────────────────────────────────────────

export const activity = {
  /** Who changed what in this workspace, newest first. Workspace owners only. */
  list: (params?: { skip?: number; limit?: number; category?: ActivityCategory }) => {
    const qs = new URLSearchParams()
    if (params?.skip !== undefined) qs.set('skip', String(params.skip))
    if (params?.limit !== undefined) qs.set('limit', String(params.limit))
    if (params?.category) qs.set('category', params.category)
    const query = qs.toString()
    return request<ActivityLogEntry[]>(`/activity${query ? `?${query}` : ''}`)
  },
}

// ── Audit Logs ──────────────────────────────────────────────────────

export const logs = {
  /**
   * Get the full audit trail for a single document extraction.
   * Includes extraction result, template info, and all webhook delivery attempts.
   */
  get: (documentId: string) =>
    request<DocumentLogDetailResponse>(`/logs/${documentId}`),

  /** Re-queue a document that failed for a temporary reason (files too, while the original is kept). */
  retry: (documentId: string) =>
    request<DocumentLogResponse>(`/logs/${documentId}/retry`, { method: 'POST' }),

  /**
   * Submit human corrections for an extraction.
   * This updates the log status to SUCCESS, stores the correction for prompt injection,
   * and fires the final outbound webhook.
   */
  correct: (documentId: string, correctedJson: Record<string, unknown>) =>
    request<DocumentLogDetailResponse>(`/logs/${documentId}/correct`, {
      method: 'POST',
      body: JSON.stringify({ correctedJson }),
    }),

  /** The stored original as a Blob (render with an object URL). 410 once it was deleted. */
  file: async (documentId: string): Promise<Blob> => (await send(`/logs/${documentId}/file`)).blob(),

  /** "Discard original": delete the stored file and text now; extracted data stays. */
  discardOriginal: (documentId: string) =>
    request<DocumentLogDetailResponse>(`/logs/${documentId}/original`, { method: 'DELETE' }),

  /** Flagged documents whose original will be deleted within `withinDays` days (reminder banner). */
  expiring: (withinDays = 7) => request<ExpiringOriginal[]>(`/logs/expiring?withinDays=${withinDays}`),

  /** Share of reviewed fields kept as extracted, overall and per template. */
  reviewStats: (days = 30) => request<ReviewStats>(`/logs/review-stats?days=${days}`),
}
