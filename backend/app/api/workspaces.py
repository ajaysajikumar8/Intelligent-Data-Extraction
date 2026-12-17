from fastapi import APIRouter, Depends, HTTPException, Request, status
from prisma.models import User, Workspace

from app.core.auth import get_current_user, get_current_workspace, require_role
from app.core.db import db
from app.core.encryption import encrypt
from app.core.security import generate_api_key
from app.core.signup_guard import client_ip
from app.models.schemas import (
    GeminiKeyUpdate,
    GeminiKeyUpdateResponse,
    PlatformFallbackUpdate,
    Role,
    UserResponse,
    WorkspaceRotateApiKeyResponse,
    WorkspacePreferencesUpdate,
    WorkspaceUpdate,
    WorkspaceWithPlanResponse,
)
from app.services import activity, gemini_service

router = APIRouter()


@router.get("/current", response_model=WorkspaceWithPlanResponse)
async def get_current_workspace_details(
    workspace: Workspace = Depends(get_current_workspace),
) -> WorkspaceWithPlanResponse:
    """
    Get active workspace details and attached billing Plan.
    Accessible via Bearer token or X-API-Key header.
    """
    full_workspace = await db.workspace.find_unique(
        where={"id": workspace.id},
        include={"plan": True},
    )
    if not full_workspace:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found.",
        )
    return WorkspaceWithPlanResponse.model_validate(full_workspace)


@router.put("/current", response_model=WorkspaceWithPlanResponse)
async def update_current_workspace(
    payload: WorkspaceUpdate,
    request: Request,
    current_user: User = Depends(require_role(Role.OWNER)),
) -> WorkspaceWithPlanResponse:
    """
    Update workspace metadata (e.g. name).
    Restricted to workspace OWNER role.
    """
    before = await db.workspace.find_unique(where={"id": current_user.workspaceId})
    updated_workspace = await db.workspace.update(
        where={"id": current_user.workspaceId},
        data={"name": payload.name},
        include={"plan": True},
    )
    if not updated_workspace:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found.",
        )
    if before and before.name != payload.name:
        await activity.record(
            current_user.workspaceId, "workspace.renamed",
            f"Workspace renamed from \"{before.name}\" to \"{payload.name}\"",
            actor=activity.actor_for(current_user),
        )
    return WorkspaceWithPlanResponse.model_validate(updated_workspace)


@router.post("/current/api-key/rotate", response_model=WorkspaceRotateApiKeyResponse)
async def rotate_workspace_api_key(
    request: Request,
    current_user: User = Depends(require_role(Role.OWNER)),
) -> WorkspaceRotateApiKeyResponse:
    """
    Regenerate workspace API Key.
    Restricted to workspace OWNER role. Invalidates existing API Key.
    """
    new_api_key = generate_api_key()
    await db.workspace.update(
        where={"id": current_user.workspaceId},
        data={"apiKey": new_api_key},
    )
    await activity.record(
        current_user.workspaceId, "api_key.rotated", "Workspace API key rotated; the old key no longer works",
        actor=activity.actor_for(current_user), ip=client_ip(request),
    )
    return WorkspaceRotateApiKeyResponse(apiKey=new_api_key)


@router.put("/current/gemini-key", response_model=GeminiKeyUpdateResponse)
async def save_gemini_key(
    payload: GeminiKeyUpdate,
    request: Request,
    current_user: User = Depends(require_role(Role.OWNER)),
) -> GeminiKeyUpdateResponse:
    """
    Validate and save the workspace's custom Gemini API key (BYOAK).
    Restricted to workspace OWNER role.

    The key is verified with a live, lightweight Gemini call before being
    encrypted (Fernet, ENCRYPTION_KEY) and written to the database — this
    catches typos/revoked keys at save time instead of at extraction time.
    """
    try:
        await gemini_service.validate_api_key(payload.apiKey)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )

    existing = await db.workspace.find_unique(where={"id": current_user.workspaceId})
    await db.workspace.update(
        where={"id": current_user.workspaceId},
        data={"geminiApiKey": encrypt(payload.apiKey)},
    )
    await activity.record(
        current_user.workspaceId, "gemini_key.set",
        "Own Gemini API key " + ("replaced" if existing and existing.geminiApiKey else "added"),
        actor=activity.actor_for(current_user), ip=client_ip(request),
    )
    return GeminiKeyUpdateResponse()


@router.delete("/current/gemini-key", response_model=WorkspaceWithPlanResponse)
async def delete_gemini_key(
    request: Request,
    current_user: User = Depends(require_role(Role.OWNER)),
) -> WorkspaceWithPlanResponse:
    """
    Remove the workspace's custom Gemini API key.
    Restricted to workspace OWNER role. Extractions fall back to the
    platform key logic governed by `allowPlatformFallback`.
    """
    updated_workspace = await db.workspace.update(
        where={"id": current_user.workspaceId},
        data={"geminiApiKey": None},
        include={"plan": True},
    )
    await activity.record(
        current_user.workspaceId, "gemini_key.removed", "Own Gemini API key removed",
        actor=activity.actor_for(current_user), ip=client_ip(request),
    )
    return WorkspaceWithPlanResponse.model_validate(updated_workspace)


@router.put("/current/platform-fallback", response_model=WorkspaceWithPlanResponse)
async def set_platform_fallback(
    payload: PlatformFallbackUpdate,
    current_user: User = Depends(require_role(Role.OWNER)),
) -> WorkspaceWithPlanResponse:
    """
    Toggle the Platform Key Fallback kill switch.
    Restricted to workspace OWNER role.

    Enabling it is explicit consent to be billed for platform Gemini usage
    when the workspace's own key (if any) hits quota — so it requires an
    active paid plan. Disabling it is always allowed.
    """
    if payload.enabled:
        workspace = await db.workspace.find_unique(
            where={"id": current_user.workspaceId},
            include={"plan": True},
        )
        if not workspace or not workspace.plan or workspace.plan.priceUsdCents <= 0:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Platform Key Fallback requires a paid plan. Upgrade to enable this.",
            )

    updated_workspace = await db.workspace.update(
        where={"id": current_user.workspaceId},
        data={"allowPlatformFallback": payload.enabled},
        include={"plan": True},
    )
    await activity.record(
        current_user.workspaceId,
        "platform_fallback.enabled" if payload.enabled else "platform_fallback.disabled",
        "Platform key fallback " + ("enabled" if payload.enabled else "disabled"),
        actor=activity.actor_for(current_user),
    )
    return WorkspaceWithPlanResponse.model_validate(updated_workspace)


@router.get("/current/members", response_model=list[UserResponse])
async def get_workspace_members(
    workspace: Workspace = Depends(get_current_workspace),
) -> list[UserResponse]:
    """
    List all active user members of the current workspace.
    """
    users = await db.user.find_many(
        where={"workspaceId": workspace.id, "isActive": True},
        order={"createdAt": "asc"},
    )
    return [UserResponse.model_validate(u) for u in users]


_PREFERENCE_LABELS = {
    "dateOrder": ("Dates in documents", {"DMY": "day first", "MDY": "month first", None: "ask when unsure"}),
    "dateFormat": ("Saved date format", {"ISO": "YYYY-MM-DD", "DMY": "DD/MM/YYYY", "MDY": "MM/DD/YYYY"}),
    "decimalSeparator": ("Amounts in documents", {"DOT": "1,234.56", "COMMA": "1.234,56", None: "ask when unsure"}),
}


@router.put("/current/preferences", response_model=WorkspaceWithPlanResponse)
async def update_preferences(
    payload: WorkspacePreferencesUpdate,
    current_user: User = Depends(require_role(Role.OWNER)),
) -> WorkspaceWithPlanResponse:
    """
    Document format preferences: how documents print dates and amounts, and how extracted
    dates are saved (ADR 017). Applies to documents processed from now on. Owner only.
    """
    changes = {k: getattr(payload, k) for k in payload.model_fields_set}
    if changes.get("dateFormat", "ISO") is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="dateFormat cannot be empty.")
    before = await db.workspace.find_unique(where={"id": current_user.workspaceId})
    updated = await db.workspace.update(
        where={"id": current_user.workspaceId},
        data=changes,  # type: ignore[arg-type]
        include={"plan": True},
    )
    if not updated or not before:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")
    for key, value in changes.items():
        old = getattr(getattr(before, key), "value", getattr(before, key))
        if old != value:
            label, names = _PREFERENCE_LABELS[key]
            await activity.record(
                current_user.workspaceId, "workspace.preferences_changed",
                f"{label}: {names.get(old, old)} → {names.get(value, value)}",
                actor=activity.actor_for(current_user),
            )
    return WorkspaceWithPlanResponse.model_validate(updated)
