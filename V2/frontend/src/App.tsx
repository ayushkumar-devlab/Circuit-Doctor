import { useEffect, useState } from 'react'
import { LoadingSkeleton } from './components/LoadingSkeleton'
import { LabLayout, type AppView } from './layouts/LabLayout'
import { ConfirmationPage } from './pages/ConfirmationPage'
import { DashboardPage } from './pages/DashboardPage'
import { DiagnosticWorkspacePage } from './pages/DiagnosticWorkspacePage'
import { ReportPage } from './pages/ReportPage'
import { ApiError, apiClient } from './services/api'
import type {
  ConfirmSessionResponse,
  CreateSessionResponse,
  HealthResponse,
  ObservationResponse,
  RecentSessionSummary,
  SessionDetailResponse,
} from './types/api'
import { formatApiErrorMessage } from './utils/errors'
import {
  applyPerceptionResultToSession,
  createPendingPerceptionDetail,
  hasActiveDiagnosticLab,
  isPendingPerceptionSession,
  resolveViewForSession,
} from './utils/recovery'
import {
  getActiveSessionId,
  loadRecentSessions,
  saveRecentSession,
  setActiveSessionId,
} from './utils/sessionStorage'

export function App() {
  const [view, setView] = useState<AppView>('dashboard')
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [healthError, setHealthError] = useState<string | null>(null)

  const [session, setSession] = useState<SessionDetailResponse | null>(null)
  const [pendingPerceptionSession, setPendingPerceptionSession] =
    useState<SessionDetailResponse | null>(null)
  const [circuitImageUrl, setCircuitImageUrl] = useState<string | null>(null)
  const [lastObsRes, setLastObsRes] = useState<ObservationResponse | null>(null)
  const [recentSessions, setRecentSessions] = useState<RecentSessionSummary[]>(
    () => loadRecentSessions()
  )
  const [hydrating, setHydrating] = useState(false)
  const [hydrateError, setHydrateError] = useState<string | null>(null)

  useEffect(() => {
    apiClient
      .getHealth()
      .then((res) => {
        setHealth(res)
        setHealthError(null)
      })
      .catch((err) => {
        setHealth(null)
        setHealthError(
          err instanceof ApiError ? err.message : 'Backend unreachable'
        )
      })
  }, [])

  // Restore active session across page refreshes
  useEffect(() => {
    const savedId = getActiveSessionId()
    if (!savedId) return
    setHydrating(true)
    apiClient
      .getSession(savedId)
      .then((loaded) => {
        if (isPendingPerceptionSession(loaded)) {
          setPendingPerceptionSession(loaded)
          setSession(null)
          setView('dashboard')
        } else {
          setPendingPerceptionSession(null)
          setSession(loaded)
          setView(resolveViewForSession(loaded))
        }
      })
      .catch((err) => {
        if (err instanceof ApiError && (err.status === 404 || err.status === 410)) {
          setActiveSessionId(null)
        }
        setHydrateError(
          formatApiErrorMessage(
            err,
            'Previous session could not be restored. You can retry or open it from Recent Sessions.'
          )
        )
      })
      .finally(() => setHydrating(false))
  }, [])

  const recordSummary = (s: SessionDetailResponse) => {
    const active = s.confirmed_circuit || s.detected_circuit
    saveRecentSession({
      session_id: s.session_id,
      problem_description: s.problem_description,
      topology: active.topology,
      status: s.status,
      updated_at: s.updated_at,
    })
    setRecentSessions(loadRecentSessions())
  }

  useEffect(() => {
    return () => {
      if (circuitImageUrl) URL.revokeObjectURL(circuitImageUrl)
    }
  }, [circuitImageUrl])

  const handlePendingPerceptionCreated = (
    sessionId: string,
    problem: string
  ) => {
    const pending = createPendingPerceptionDetail(sessionId, problem)
    setPendingPerceptionSession(pending)
    setSession(null)
    setActiveSessionId(sessionId)
    recordSummary(pending)
  }

  const handleClearPendingPerception = () => {
    setPendingPerceptionSession(null)
    setActiveSessionId(null)
    setHydrateError(null)
  }

  const handleSessionCreated = (
    res: CreateSessionResponse,
    problem: string,
    imageFile: File | null,
    options?: { manualMode?: boolean }
  ) => {
    if (circuitImageUrl) URL.revokeObjectURL(circuitImageUrl)
    setCircuitImageUrl(imageFile ? URL.createObjectURL(imageFile) : null)
    const initial = applyPerceptionResultToSession(
      pendingPerceptionSession,
      res,
      problem,
      options
    )
    setPendingPerceptionSession(null)
    setSession(initial)
    setLastObsRes(null)
    setHydrateError(null)
    setActiveSessionId(res.session_id)
    recordSummary(initial)
    setView('confirm')
  }

  const handleDemoSessionCreated = (demoSession: SessionDetailResponse) => {
    if (circuitImageUrl) URL.revokeObjectURL(circuitImageUrl)
    setCircuitImageUrl(null)
    setPendingPerceptionSession(null)
    setSession(demoSession)
    setLastObsRes(null)
    setHydrateError(null)
    setActiveSessionId(demoSession.session_id)
    recordSummary(demoSession)
    setView('confirm')
  }

  const handleOpenSession = async (sessionId: string) => {
    const loaded = await apiClient.getSession(sessionId)
    if (circuitImageUrl) URL.revokeObjectURL(circuitImageUrl)
    setCircuitImageUrl(null)
    setLastObsRes(null)
    setHydrateError(null)
    setActiveSessionId(loaded.session_id)
    recordSummary(loaded)

    if (isPendingPerceptionSession(loaded)) {
      setPendingPerceptionSession(loaded)
      setSession(null)
      setView('dashboard')
      return
    }

    setPendingPerceptionSession(null)
    setSession(loaded)
    setView(resolveViewForSession(loaded))
  }

  const handleConfirmed = async (res: ConfirmSessionResponse) => {
    const loaded = await apiClient.getSession(res.session_id)
    setSession(loaded)
    recordSummary(loaded)
    setView('lab')
  }

  const handleSessionUpdated = (
    updated: SessionDetailResponse,
    obsRes?: ObservationResponse
  ) => {
    setSession(updated)
    if (obsRes) setLastObsRes(obsRes)
    recordSummary(updated)
  }

  const isConfirmed = hasActiveDiagnosticLab(session)

  return (
    <LabLayout
      currentView={view}
      hasSession={Boolean(session)}
      isConfirmed={isConfirmed}
      health={health}
      healthError={healthError}
      onNavigate={(target) => {
        setHydrateError(null)
        setView(target)
      }}
    >
      {hydrateError && (
        <div
          role="alert"
          className="mb-4 border border-warning bg-warning/10 text-warning px-4 py-2.5 rounded-sm text-xs font-mono"
        >
          {hydrateError}
        </div>
      )}

      {hydrating ? (
        <LoadingSkeleton message="Analysing evidence..." />
      ) : view === 'dashboard' || !session ? (
        <DashboardPage
          recentSessions={recentSessions}
          pendingPerceptionSession={pendingPerceptionSession}
          onPendingPerceptionCreated={handlePendingPerceptionCreated}
          onClearPendingPerception={handleClearPendingPerception}
          onSessionCreated={handleSessionCreated}
          onDemoSessionCreated={handleDemoSessionCreated}
          onOpenSession={handleOpenSession}
        />
      ) : view === 'confirm' && !isConfirmed ? (
        <ConfirmationPage
          session={session}
          circuitImageUrl={circuitImageUrl}
          onConfirmed={handleConfirmed}
        />
      ) : view === 'report' ? (
        <ReportPage
          sessionId={session.session_id}
          onBack={() => setView(isConfirmed ? 'lab' : 'confirm')}
        />
      ) : (
        <DiagnosticWorkspacePage
          session={session}
          circuitImageUrl={circuitImageUrl}
          lastObservationResult={lastObsRes}
          onSessionUpdated={handleSessionUpdated}
          onOpenReport={() => setView('report')}
        />
      )}
    </LabLayout>
  )
}

export default App
