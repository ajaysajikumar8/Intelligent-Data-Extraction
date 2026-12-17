/**
 * types.ts — TypeScript interfaces mirroring backend Pydantic schemas.
 * Keep in sync with backend/app/models/schemas.py.
 */

// ── Enums ──────────────────────────────────────────────────────────────────

export type Role = 'OWNER' | 'MEMBER'

export type Source = 'MANUAL' | 'API' | 'EMAIL' | 'WEBHOOK'

export type ExtractionStatus =
  | 'PENDING'
  | 'PROCESSING'
  | 'SUCCESS'
  | 'NEEDS_REVIEW'
  | 'FAILED'
  | 'UNMATCHED'

export type WebhookEventType = 'SUCCESS' | 'NEEDS_REVIEW' | 'FAILED' | 'UNMATCHED'

export type ThemeMode = 'system' | 'light' | 'dark'

// ── Auth / User ────────────────────────────────────────────────────────────

export interface UserResponse {
  id: string
  email: string
  name: string | null
  googleId: string | null
  avatarUrl: string | null
  workspaceId: string
  role: Role
  isActive: boolean
  /** null until the address is confirmed via the emailed link; trial credits unlock on verify. */
  emailVerifiedAt: string | null
  createdAt: string
}

export interface VerifyEmailResponse {
  status: string
  trialExtractionsGranted: number
}

export interface PlanResponse {
  id: string
  name: string
  slug: string
  maxExtractionsPerMonth: number | null
  maxTemplates: number | null
  maxWebhooks: number | null
  maxUsers: number | null
  priceUsdCents: number
  isActive: boolean
}

export interface WorkspaceResponse {
  id: string
  name: string
  slug: string
  apiKey: string
  inboundSecret: string
  planId: string
  createdAt: string
  plan: PlanResponse
  geminiApiKeySet: boolean
  allowPlatformFallback: boolean
  /** Free-trial extractions left on the platform key (used only while no own key is set). */
  trialExtractionsRemaining: number
  /** Document format preferences (ADR 017). null = "ask me when unsure". */
  dateOrder: DateOrder | null
  dateFormat: DateFormat
  decimalSeparator: DecimalSeparator | null
}

export type DateOrder = 'DMY' | 'MDY'
export type DateFormat = 'ISO' | 'DMY' | 'MDY'
export type DecimalSeparator = 'DOT' | 'COMMA'

/** Only the keys sent are changed; null resets order/separator to "ask me when unsure". */
export interface WorkspacePreferencesUpdate {
  dateOrder?: DateOrder | null
  dateFormat?: DateFormat
  decimalSeparator?: DecimalSeparator | null
}

export interface TokenResponse {
  access_token: string
  token_type: string
  user: UserResponse
  workspace: WorkspaceResponse
}

// ── Templates ──────────────────────────────────────────────────────────────

export interface TemplateResponse {
  id: string
  workspaceId: string
  name: string
  description: string | null
  /** The extraction schema dict (serialized as `schema` from backend) */
  schema: Record<string, unknown>
  version: number
  isActive: boolean
  fieldCount: number
  createdAt: string
  updatedAt: string
}

export interface LibraryTemplateResponse {
  slug: string
  name: string
  description: string | null
  schema: Record<string, unknown>
  fieldCount: number
}

/** A template proposed from a sample document (ADR 019). Nothing is saved until the user creates it. */
export interface TemplateSuggestion {
  name: string
  description: string | null
  schema: Record<string, unknown>
  /** True when the suggestion used one of the workspace's free-trial extractions. */
  trialCreditUsed: boolean
}

export interface TemplateCreate {
  name: string
  description?: string
  schema: Record<string, unknown>
}

export interface TemplateUpdate {
  name?: string
  description?: string
  schema?: Record<string, unknown>
  isActive?: boolean
}

// ── Results table (GET /templates/{id}/rows) ───────────────────────────────

export interface TableColumn {
  /** Key into `TableRow.values`; "line_items.amount" for an expanded list column. */
  key: string
  label: string
  type: 'text' | 'number' | 'date' | 'money' | 'boolean' | 'list'
}

export interface TableRow {
  documentId: string
  fileName: string | null
  status: ExtractionStatus
  createdAt: string
  values: Record<string, unknown>
}

export interface TemplateRowsResponse {
  columns: TableColumn[]
  rows: TableRow[]
  /** Documents (not rows) matching the filters. */
  total: number
}

export interface TemplateRowsQuery {
  skip?: number
  limit?: number
  status?: ExtractionStatus[]
  /** "expand" = one row per line item, document fields repeated. */
  lineItems?: 'collapse' | 'expand'
}

// ── Document Logs ──────────────────────────────────────────────────────────

/** Live progress written by the extraction pipeline while a document is PENDING/PROCESSING. */
export interface ExtractionProgress {
  stage: 'CLASSIFYING' | 'EXTRACTING'
  attempt: number
  maxAttempts: number
  /** Set (to a failure code such as AI_BUSY) while the pipeline is waiting to retry. */
  retryReason: string | null
  /** The next attempt runs on the configured backup model (primary was overloaded). */
  usingBackupModel?: boolean
}

export type ApiKeySource = 'WORKSPACE' | 'PLATFORM' | 'TRIAL_CREDIT' | 'WORKSPACE_THEN_PLATFORM'

export interface DocumentLogResponse {
  id: string
  workspaceId: string
  templateId: string | null
  userId: string | null
  source: Source
  status: ExtractionStatus
  rawInput: string | null
  rawInputUrl: string | null
  fileName: string | null
  mimeType: string | null
  extractedJson: Record<string, unknown> | unknown[] | null
  confidenceScores: Record<string, 'High' | 'Medium' | 'Low'> | null
  validationErrors: unknown[] | Record<string, unknown> | null
  processingMs: number | null
  progress: ExtractionProgress | null
  /** Whose Gemini key paid for the run; null if it never reached the AI or predates tracking. */
  apiKeySource: ApiKeySource | null
  /** Gemini model of the last successful call. */
  modelUsed: string | null
  /** Business checks (ADR 017); null for documents processed before checks existed. */
  checks: DocumentCheck[] | null
  /** True while the uploaded original can be fetched with `logs.file()` (ADR 018). */
  hasFile: boolean
  /** When the original (file and text) will be deleted; null while in flight. */
  originalExpiresAt: string | null
  /** Set once the original was deleted (expired or discarded). */
  originalDeletedAt: string | null
  createdAt: string
}

/** One business-check finding (ADR 017). Any `warning` sends a document to review. */
export interface DocumentCheck {
  /** e.g. date_ambiguous, date_order_mismatch, date_two_digit_year, date_unreadable, date_converted,
   *  amount_ambiguous, amount_unreadable, totals_mismatch, credit_note_sign, duplicate_document */
  code: string
  severity: 'warning' | 'info'
  /** Field path: "invoice_date", or "line_items[0].amount" inside a list. */
  field?: string
  message: string
  /** The printed value as it appeared in the document. */
  original?: unknown
  /** Possible readings (ISO dates, or numbers) for one-click review. */
  options?: unknown[]
  /** For duplicate_document: the earlier document. */
  relatedDocumentId?: string
}

/** A flagged document whose original will be deleted soon (GET /logs/expiring). */
export interface TemplateReviewStats {
  templateId: string
  name: string
  documents: number
  fieldsReviewed: number
  fieldsUnchanged: number
}

/** How often reviewed values were right as extracted (GET /logs/review-stats). */
export interface ReviewStats {
  days: number
  reviewedDocuments: number
  correctedDocuments: number
  /** Succeeded without ever needing review. */
  noReviewDocuments: number
  fieldsReviewed: number
  fieldsUnchanged: number
  templates: TemplateReviewStats[]
}

export interface ExpiringOriginal {
  id: string
  fileName: string | null
  status: ExtractionStatus
  originalExpiresAt: string
}

// ── Workspace Members ──────────────────────────────────────────────────────

export interface WorkspaceMember {
  id: string
  email: string
  name: string | null
  role: Role
  isActive: boolean
  createdAt: string
}

// ── Pagination wrapper (future use) ───────────────────────────────────────

export interface PaginatedResponse<T> {
  items: T[]
  total: number
  skip: number
  limit: number
}

// ── API Error ──────────────────────────────────────────────────────────────

export interface ApiErrorDetail {
  detail: string | { msg: string; loc: string[] }[]
}

// ── Webhook types ──────────────────────────────────────────────────────────

export interface WebhookResponse {
  id: string
  workspaceId: string
  url: string
  secret: string
  description: string | null
  eventTypes: WebhookEventType[]
  templateIds: string[]
  isActive: boolean
  lastPingAt: string | null
  failureCount: number
  createdAt: string
  updatedAt: string
}

export interface WebhookCreate {
  url: string
  description?: string
  eventTypes?: WebhookEventType[]
  templateIds?: string[]
}

export interface WebhookUpdate {
  url?: string
  description?: string
  eventTypes?: WebhookEventType[]
  templateIds?: string[]
  isActive?: boolean
}

export interface WebhookDeliveryResponse {
  id: string
  webhookId: string
  documentLogId: string
  statusCode: number | null
  responseBody: string | null
  durationMs: number | null
  error: string | null
  createdAt: string
}

export interface InboundSecretResponse {
  inboundSecret: string
  inboundUrl: string
  message: string
}

export interface DocumentLogDetailResponse extends DocumentLogResponse {
  webhookDeliveries: WebhookDeliveryResponse[]
}

// ── Activity log ───────────────────────────────────────────────────────────

export type ActivityCategory = 'auth' | 'keys' | 'webhooks' | 'templates' | 'documents' | 'workspace'

export interface ActivityLogEntry {
  id: string
  actorUserId: string | null
  /** Snapshot taken when it happened: an email, "API key" or "System". */
  actorLabel: string
  /** Dotted action, e.g. "template.updated". */
  action: string
  targetType: string | null
  targetId: string | null
  summary: string
  /** Only recorded for sign-in and key events. */
  ipAddress: string | null
  createdAt: string
}
