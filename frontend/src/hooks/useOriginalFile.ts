import { useEffect, useState } from 'react'
import { ApiError, logs } from '../lib/api'
import type { DocumentLogResponse } from '../lib/types'

export interface OriginalFile {
  /** Object URL of the stored original; revoked automatically when it is replaced or the caller unmounts. */
  url: string | null
  mimeType: string | null
  loading: boolean
  /** The original was deleted (HTTP 410) before the page learned about it. */
  deleted: boolean
  error: string | null
}

const IDLE: OriginalFile = { url: null, mimeType: null, loading: false, deleted: false, error: null }

type OriginalRef = Pick<DocumentLogResponse, 'id' | 'hasFile' | 'originalDeletedAt' | 'mimeType'>

/**
 * Fetches a document's stored original once (the endpoint needs the auth header, so a plain
 * <img src> cannot be used) and exposes it as an object URL. Does nothing for pasted text or
 * once the original was deleted.
 */
export function useOriginalFile(log: OriginalRef): OriginalFile {
  const { id, hasFile, originalDeletedAt, mimeType: logMimeType } = log
  const shouldFetch = hasFile && !originalDeletedAt
  const [state, setState] = useState<OriginalFile & { forId: string | null }>({ ...IDLE, forId: null })

  useEffect(() => {
    if (!shouldFetch) return
    let cancelled = false
    let objectUrl: string | null = null
    setState({ ...IDLE, loading: true, forId: id })

    logs.file(id)
      .then((blob) => {
        if (cancelled) return // stale response: another document is open now
        objectUrl = URL.createObjectURL(blob)
        setState({ ...IDLE, url: objectUrl, mimeType: blob.type || logMimeType, forId: id })
      })
      .catch((e: unknown) => {
        if (cancelled) return
        if (e instanceof ApiError && e.status === 410) setState({ ...IDLE, deleted: true, forId: id })
        else setState({ ...IDLE, error: e instanceof Error ? e.message : 'Could not load the original', forId: id })
      })

    return () => {
      cancelled = true
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [id, shouldFetch, logMimeType])

  // Never expose a previous document's URL (it is revoked) while the next one loads.
  if (!shouldFetch) return IDLE
  if (state.forId !== id) return { ...IDLE, loading: true }
  return state
}
