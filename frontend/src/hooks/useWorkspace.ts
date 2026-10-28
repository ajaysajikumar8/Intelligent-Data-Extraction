import { useSyncExternalStore } from 'react'
import { workspaces } from '../lib/api'
import { getUser, getWorkspace, setWorkspace } from '../lib/auth'
import type { WorkspacePreferencesUpdate, WorkspaceResponse } from '../lib/types'

/**
 * Shared, in-memory copy of the current workspace. Every component that calls `useWorkspace`
 * reads the same value and the first one triggers a single fetch, so a review screen with many
 * date fields does not refetch per field. Refreshed at most every 30 seconds.
 */

const STALE_MS = 30_000

let current: WorkspaceResponse | null = getWorkspace()
let fetchedAt = 0
let inflight: Promise<void> | null = null
const listeners = new Set<() => void>()

function emit() {
  listeners.forEach((l) => l())
}

function load() {
  if (inflight) return
  inflight = workspaces
    .get()
    .then((fresh) => {
      current = fresh
      fetchedAt = Date.now()
      setWorkspace(fresh)
    })
    .catch(() => {})
    .finally(() => {
      inflight = null
      emit()
    })
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  // A different account may have signed in since the cache was filled.
  const stored = getWorkspace()
  if (stored?.id !== current?.id) {
    current = stored
    fetchedAt = 0
  }
  if (Date.now() - fetchedAt > STALE_MS) load()
  return () => { listeners.delete(listener) }
}

const getSnapshot = () => current

export async function savePreferences(update: WorkspacePreferencesUpdate): Promise<WorkspaceResponse> {
  const updated = await workspaces.updatePreferences(update)
  current = updated
  fetchedAt = Date.now()
  setWorkspace(updated)
  emit()
  return updated
}

export function useWorkspace(): WorkspaceResponse | null {
  return useSyncExternalStore(subscribe, getSnapshot)
}

/** The server enforces this; the UI only uses it to hide controls. */
export function useIsOwner(): boolean {
  return getUser()?.role === 'OWNER'
}
