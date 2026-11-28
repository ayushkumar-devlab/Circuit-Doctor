import type { RecentSessionSummary } from '../types/api'

const RECENT_SESSIONS_KEY = 'circuit_doc_recent_sessions_v2'
const ACTIVE_SESSION_KEY = 'circuit_doc_active_session_id_v2'
const MAX_RECENT = 8

/**
 * Store only lightweight session metadata (IDs, problem text, topology, status).
 * Never stores raw circuit photographs or sensitive secrets in localStorage.
 */
export function loadRecentSessions(): RecentSessionSummary[] {
  try {
    const raw = localStorage.getItem(RECENT_SESSIONS_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed.filter(
      (item): item is RecentSessionSummary =>
        Boolean(item && typeof item.session_id === 'string')
    )
  } catch {
    return []
  }
}

export function saveRecentSession(summary: RecentSessionSummary): void {
  try {
    const existing = loadRecentSessions().filter(
      (s) => s.session_id !== summary.session_id
    )
    const next = [summary, ...existing].slice(0, MAX_RECENT)
    localStorage.setItem(RECENT_SESSIONS_KEY, JSON.stringify(next))
  } catch {
    // Ignore storage quota errors
  }
}

export function getActiveSessionId(): string | null {
  try {
    return localStorage.getItem(ACTIVE_SESSION_KEY)
  } catch {
    return null
  }
}

export function setActiveSessionId(sessionId: string | null): void {
  try {
    if (sessionId) {
      localStorage.setItem(ACTIVE_SESSION_KEY, sessionId)
    } else {
      localStorage.removeItem(ACTIVE_SESSION_KEY)
    }
  } catch {
    // Ignore storage errors
  }
}
