from datetime import datetime
from enum import Enum
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator, computed_field

from app.core import field_spec


# ==============================================================================
# ENUMS
# ==============================================================================

class Role(str, Enum):
    OWNER = "OWNER"
    MEMBER = "MEMBER"


class Source(str, Enum):
    MANUAL = "MANUAL"
    API = "API"
    EMAIL = "EMAIL"
    WEBHOOK = "WEBHOOK"


class ApiKeySource(str, Enum):
    WORKSPACE = "WORKSPACE"
    PLATFORM = "PLATFORM"
    TRIAL_CREDIT = "TRIAL_CREDIT"
    WORKSPACE_THEN_PLATFORM = "WORKSPACE_THEN_PLATFORM"


class ExtractionStatus(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    UNMATCHED = "UNMATCHED"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class WebhookEventType(str, Enum):
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    UNMATCHED = "UNMATCHED"
    NEEDS_REVIEW = "NEEDS_REVIEW"


# ==============================================================================
# PLAN SCHEMAS
# ==============================================================================

class PlanBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    slug: str = Field(..., min_length=1, max_length=50)
    maxExtractionsPerMonth: int | None = None
    maxTemplates: int | None = None
    maxWebhooks: int | None = None
    maxUsers: int | None = None
    priceUsdCents: int = Field(default=0, ge=0)
    isActive: bool = True


class PlanResponse(PlanBase):
    model_config = ConfigDict(from_attributes=True)

    id: str
    createdAt: datetime
    updatedAt: datetime


# ==============================================================================
# WORKSPACE SCHEMAS
# ==============================================================================

class WorkspaceCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    slug: str = Field(..., min_length=1, max_length=50, pattern=r"^[a-z0-9-]+$")


class WorkspaceUpdate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)


class ActivityLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    actorUserId: str | None = None
    actorLabel: str
    action: str
    targetType: str | None = None
    targetId: str | None = None
    summary: str
    ipAddress: str | None = None
    createdAt: datetime


class WorkspaceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    slug: str
    apiKey: str
    inboundSecret: str
    planId: str
    createdAt: datetime
    allowPlatformFallback: bool = False
    trialExtractionsRemaining: int = 0
    geminiApiKey: str | None = Field(default=None, exclude=True)
    # Document format preferences (ADR 017); null order/separator = "ask me when unsure".
    dateOrder: Literal["DMY", "MDY"] | None = None
    dateFormat: Literal["ISO", "DMY", "MDY"] = "ISO"
    decimalSeparator: Literal["DOT", "COMMA"] | None = None

    @computed_field  # type: ignore[misc]
    @property
    def geminiApiKeySet(self) -> bool:
        """True when a custom BYOAK key is configured. Never exposes the raw value."""
        return bool(self.geminiApiKey)


class WorkspaceRotateApiKeyResponse(BaseModel):
    apiKey: str
    message: str = "API key regenerated successfully."


class WorkspaceWithPlanResponse(WorkspaceResponse):
    plan: PlanResponse


class GeminiKeyUpdate(BaseModel):
    apiKey: str = Field(..., min_length=10, max_length=200)


class GeminiKeyUpdateResponse(BaseModel):
    status: str = "ok"
    geminiApiKeySet: bool = True


class PlatformFallbackUpdate(BaseModel):
    enabled: bool


class WorkspacePreferencesUpdate(BaseModel):
    """
    Document format preferences (ADR 017). Only the fields sent are changed; send null for
    dateOrder / decimalSeparator to go back to "ask me when unsure".
    """
    model_config = ConfigDict(extra="forbid")

    dateOrder: Literal["DMY", "MDY"] | None = None
    dateFormat: Literal["ISO", "DMY", "MDY"] | None = None
    decimalSeparator: Literal["DOT", "COMMA"] | None = None


# ==============================================================================
# USER & AUTH SCHEMAS
# ==============================================================================

class UserSignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)
    name: str | None = Field(default=None, max_length=100)
    workspaceName: str | None = Field(default=None, max_length=100)


class UserLoginRequest(BaseModel):
    email: EmailStr
    password: str


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: EmailStr
    name: str | None = None
    googleId: str | None = None
    avatarUrl: str | None = None
    workspaceId: str
    role: Role
    isActive: bool
    emailVerifiedAt: datetime | None = None
    createdAt: datetime


class VerifyEmailRequest(BaseModel):
    token: str = Field(..., min_length=1, max_length=2000)


class VerifyEmailResponse(BaseModel):
    status: str = "verified"
    trialExtractionsGranted: int = 0


class ResendVerificationResponse(BaseModel):
    status: str  # "sent" | "already_verified"


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse
    workspace: WorkspaceWithPlanResponse


class TokenPayload(BaseModel):
    sub: str
    workspace_id: str
    role: Role
    exp: int | None = None



# ==============================================================================
# TEMPLATE SCHEMAS
# ==============================================================================

class LibraryTemplateResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    slug: str
    name: str
    description: str | None = None
    extractionSchema: dict[str, Any] = Field(..., alias="schema")

    @computed_field  # type: ignore[misc]
    @property
    def fieldCount(self) -> int:
        """Dynamically derived top-level key count in extraction schema."""
        return len(self.extractionSchema.keys()) if isinstance(self.extractionSchema, dict) else 0


class TemplateSuggestionResponse(BaseModel):
    """A proposed template from a sample document (ADR 019). Not saved: the user reviews it first."""
    model_config = ConfigDict(populate_by_name=True)

    name: str
    description: str | None = None
    extractionSchema: dict[str, Any] = Field(..., alias="schema")
    trialCreditUsed: bool = False


class TemplateCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    schema_: dict[str, Any] = Field(..., alias="schema", description="Target JSON schema dict for extraction target")

    @model_validator(mode="after")
    def check_field_specs(self) -> "TemplateCreate":
        _raise_on_spec_errors(self.schema_)
        return self


class TemplateUpdate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    schema_: dict[str, Any] | None = Field(default=None, alias="schema")
    isActive: bool | None = None

    @model_validator(mode="after")
    def check_field_specs(self) -> "TemplateUpdate":
        if self.schema_ is not None:
            _raise_on_spec_errors(self.schema_)
        return self


def _raise_on_spec_errors(schema: dict[str, Any]) -> None:
    """Field-builder specs must be well formed; legacy type strings are not checked (ADR 016)."""
    errors = field_spec.validate_schema(schema)
    if errors:
        raise ValueError(" ".join(errors))


class TemplateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: str
    workspaceId: str
    name: str
    description: str | None = None
    extractionSchema: dict[str, Any] = Field(..., alias="schema")
    version: int
    isActive: bool
    createdAt: datetime
    updatedAt: datetime

    @computed_field  # type: ignore[misc]
    @property
    def fieldCount(self) -> int:
        """Dynamically derived top-level key count in extraction schema."""
        return len(self.extractionSchema.keys()) if isinstance(self.extractionSchema, dict) else 0


class TableColumn(BaseModel):
    key: str
    label: str
    type: str


class TableRow(BaseModel):
    documentId: str
    fileName: str | None = None
    status: str
    createdAt: str
    values: dict[str, Any]


class TemplateRowsResponse(BaseModel):
    """A template's extractions as a table (see services/tabular.py)."""
    columns: list[TableColumn]
    rows: list[TableRow]
    total: int  # documents (not rows) matching the filters


# ==============================================================================
# DOCUMENT LOG SCHEMAS
# ==============================================================================

class DocumentLogCreate(BaseModel):
    source: Source = Source.MANUAL
    rawInput: str | None = None
    rawInputUrl: str | None = None
    fileName: str | None = None
    mimeType: str | None = None

    @model_validator(mode="after")
    def validate_input_sources(self) -> "DocumentLogCreate":
        if not self.rawInput and not self.rawInputUrl:
            raise ValueError("Either rawInput or rawInputUrl must be provided.")
        if self.rawInput and self.rawInputUrl:
            raise ValueError("rawInput and rawInputUrl are mutually exclusive.")
        return self


class DocumentLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workspaceId: str
    templateId: str | None = None
    userId: str | None = None
    source: Source
    status: ExtractionStatus
    rawInput: str | None = None
    rawInputUrl: str | None = None
    fileName: str | None = None
    mimeType: str | None = None
    extractedJson: dict[str, Any] | list[Any] | None = None
    confidenceScores: dict[str, Any] | None = None
    validationErrors: list[Any] | dict[str, Any] | None = None
    processingMs: int | None = None
    progress: dict[str, Any] | None = None
    apiKeySource: ApiKeySource | None = None
    modelUsed: str | None = None
    # Business checks (ADR 017): [{code, severity, field, message, original?, options?, relatedDocumentId?}]
    checks: list[dict[str, Any]] | None = None
    # Original document lifecycle (ADR 018). The storage key itself is never exposed: only
    # `hasFile`, True while the uploaded original can be fetched from GET /logs/{id}/file.
    hasFile: bool = False
    originalExpiresAt: datetime | None = None
    originalDeletedAt: datetime | None = None
    createdAt: datetime

    @model_validator(mode="before")
    @classmethod
    def _derive_has_file(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return data if "hasFile" in data else {**data, "hasFile": data.get("fileKey") is not None}
        # A Prisma model (from_attributes): copy the declared fields, derive hasFile from fileKey.
        values = {name: getattr(data, name) for name in cls.model_fields if hasattr(data, name)}
        values["hasFile"] = getattr(data, "fileKey", None) is not None
        return values


# ==============================================================================
# WEBHOOK ENDPOINT SCHEMAS
# ==============================================================================

class WebhookCreate(BaseModel):
    url: str = Field(..., pattern=r"^https?://")
    description: str | None = Field(default=None, max_length=200)
    eventTypes: list[WebhookEventType] = Field(default_factory=list)
    templateIds: list[str] = Field(default_factory=list)


class WebhookUpdate(BaseModel):
    url: str | None = Field(default=None, pattern=r"^https?://")
    description: str | None = Field(default=None, max_length=200)
    eventTypes: list[WebhookEventType] | None = None
    templateIds: list[str] | None = None
    isActive: bool | None = None


class WebhookResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workspaceId: str
    url: str
    secret: str
    description: str | None = None
    eventTypes: list[WebhookEventType]
    templateIds: list[str]
    isActive: bool
    lastPingAt: datetime | None = None
    failureCount: int
    createdAt: datetime
    updatedAt: datetime


# ==============================================================================
# WEBHOOK DELIVERY SCHEMAS
# ==============================================================================

class WebhookDeliveryResponse(BaseModel):
    """Audit record for a single outbound webhook delivery attempt."""
    model_config = ConfigDict(from_attributes=True)

    id: str
    webhookId: str
    documentLogId: str
    statusCode: int | None = None   # None = network failure before response
    responseBody: str | None = None
    durationMs: int | None = None
    error: str | None = None
    createdAt: datetime


class InboundResponse(BaseModel):
    message: str
    document_log_id: str


# ==============================================================================
# INBOUND WEBHOOK SCHEMAS
# ==============================================================================

class InboundSecretResponse(BaseModel):
    """Returned when a workspace's inbound secret is rotated or fetched."""
    inboundSecret: str
    inboundUrl: str   # Full URL the customer configures in SendGrid/Mailgun/Zapier
    message: str = "Inbound webhook URL ready."


# ==============================================================================
# DOCUMENT LOG DETAIL (AUDIT TRAIL)
# ==============================================================================

class DocumentLogDetailResponse(DocumentLogResponse):
    """
    Extended document log response including webhook delivery history.
    Returned by GET /api/v1/logs/{id}.
    """
    webhookDeliveries: list[WebhookDeliveryResponse] = Field(default_factory=list)


# ==============================================================================
# Review stats ("how often is it right?")
# ==============================================================================

class TemplateReviewStats(BaseModel):
    templateId: str
    name: str
    documents: int
    fieldsReviewed: int
    fieldsUnchanged: int


class ReviewStatsResponse(BaseModel):
    """Reviewed documents in the last `days` days and how many of their fields were kept as extracted."""
    days: int
    reviewedDocuments: int
    correctedDocuments: int
    noReviewDocuments: int
    fieldsReviewed: int
    fieldsUnchanged: int
    templates: list[TemplateReviewStats]
