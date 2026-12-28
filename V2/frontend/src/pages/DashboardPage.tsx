import {
  useEffect,
  useRef,
  useState,
  type DragEvent,
  type FormEvent,
} from 'react'
import {
  AlertCircle,
  ArrowRight,
  FolderOpen,
  Play,
  RefreshCw,
  Trash2,
  Upload,
} from 'lucide-react'
import { ChamferPanel } from '../components/ChamferPanel'
import { SessionStatusBadge } from '../components/Badges'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { ManualCircuitForm } from '../components/ManualCircuitForm'
import { ApiError, apiClient } from '../services/api'
import type {
  CreateSessionResponse,
  RecentSessionSummary,
  SessionDetailResponse,
} from '../types/api'
import { formatApiErrorMessage } from '../utils/errors'
import { validateCircuitImageFile } from '../utils/validation'

interface DashboardPageProps {
  recentSessions: RecentSessionSummary[]
  pendingPerceptionSession?: SessionDetailResponse | null
  onPendingPerceptionCreated?: (sessionId: string, problem: string) => void
  onClearPendingPerception?: () => void
  onSessionCreated: (
    res: CreateSessionResponse,
    problem: string,
    imageFile: File | null,
    options?: { manualMode?: boolean }
  ) => void
  onDemoSessionCreated: (session: SessionDetailResponse) => void
  onOpenSession: (sessionId: string) => Promise<void>
}

export function DashboardPage({
  recentSessions,
  pendingPerceptionSession = null,
  onPendingPerceptionCreated,
  onClearPendingPerception,
  onSessionCreated,
  onDemoSessionCreated,
  onOpenSession,
}: DashboardPageProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const submitLockRef = useRef(false)
  const demoLockRef = useRef(false)
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const [dragActive, setDragActive] = useState(false)

  const [problem, setProblem] = useState(
    () => pendingPerceptionSession?.problem_description || ''
  )
  const [specsJson, setSpecsJson] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [resumeId, setResumeId] = useState('')
  const [resumingId, setResumingId] = useState<string | null>(null)
  const [resumeError, setResumeError] = useState<string | null>(null)
  const [manualModeOpen, setManualModeOpen] = useState(false)
  const [demoSubmitting, setDemoSubmitting] = useState(false)
  const [demoError, setDemoError] = useState<string | null>(null)

  const isRecoveringPerception = Boolean(pendingPerceptionSession)

  useEffect(() => {
    if (!pendingPerceptionSession) {
      setManualModeOpen(false)
    } else if (!problem.trim()) {
      setProblem(pendingPerceptionSession.problem_description)
    }
  }, [pendingPerceptionSession, problem])

  useEffect(() => {
    return () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl)
    }
  }, [previewUrl])

  const handleFileSelection = (file: File | null) => {
    setError(null)
    if (!file) return

    const check = validateCircuitImageFile(file)
    if (!check.valid) {
      setError(check.error || 'Invalid circuit image.')
      return
    }

    if (previewUrl) URL.revokeObjectURL(previewUrl)
    setSelectedFile(file)
    setPreviewUrl(URL.createObjectURL(file))
  }

  const clearSelectedFile = () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl)
    setSelectedFile(null)
    setPreviewUrl(null)
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    setDragActive(false)
    const file = e.dataTransfer.files?.[0] || null
    handleFileSelection(file)
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (submitLockRef.current || submitting) return
    setError(null)

    if (!selectedFile) {
      setError(
        isRecoveringPerception
          ? 'Please select or re-upload your circuit photograph to retry image analysis for this session.'
          : 'Please select a circuit photograph before starting a diagnostic session.'
      )
      return
    }

    if (pendingPerceptionSession) {
      submitLockRef.current = true
      setSubmitting(true)
      try {
        const res = await apiClient.retryPerception(
          pendingPerceptionSession.session_id,
          selectedFile
        )
        onSessionCreated(
          res,
          pendingPerceptionSession.problem_description || problem.trim(),
          selectedFile
        )
      } catch (err) {
        setError(
          formatApiErrorMessage(
            err,
            'Unexpected error while retrying circuit image analysis.'
          )
        )
      } finally {
        submitLockRef.current = false
        setSubmitting(false)
      }
      return
    }

    if (!problem.trim()) {
      setError('Please describe the observed circuit problem or objective.')
      return
    }
    if (specsJson.trim()) {
      try {
        const parsed = JSON.parse(specsJson.trim())
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          setError('Optional specifications must be a valid JSON object (e.g. {"vcc_volts": 9}).')
          return
        }
      } catch {
        setError('Optional specifications contain invalid JSON syntax.')
        return
      }
    }

    submitLockRef.current = true
    setSubmitting(true)
    try {
      const res = await apiClient.createSession({
        image: selectedFile,
        problem: problem.trim(),
        specsJson: specsJson.trim() || undefined,
      })
      onSessionCreated(res, problem.trim(), selectedFile)
    } catch (err) {
      if (err instanceof ApiError && err.sessionId) {
        onPendingPerceptionCreated?.(err.sessionId, problem.trim())
      }
      setError(
        formatApiErrorMessage(
          err,
          'Could not start the circuit checks. Please try again.'
        )
      )
    } finally {
      submitLockRef.current = false
      setSubmitting(false)
    }
  }

  const handleResumeSubmit = async (e: FormEvent) => {
    e.preventDefault()
    const clean = resumeId.trim()
    if (!clean || resumingId !== null) return
    await triggerOpenSession(clean)
  }

  const triggerOpenSession = async (sessionId: string) => {
    setResumeError(null)
    setResumingId(sessionId)
    try {
      await onOpenSession(sessionId)
    } catch (err) {
      setResumeError(formatApiErrorMessage(err, 'Failed to load session.'))
    } finally {
      setResumingId(null)
    }
  }

  const handleStartDemo = async () => {
    if (demoLockRef.current || demoSubmitting) return
    demoLockRef.current = true
    setDemoSubmitting(true)
    setDemoError(null)
    try {
      const session = await apiClient.createDemoSession()
      onDemoSessionCreated(session)
    } catch (err) {
      setDemoError(formatApiErrorMessage(err, 'Could not load the NE555 demo.'))
    } finally {
      demoLockRef.current = false
      setDemoSubmitting(false)
    }
  }

  return (
    <div className="space-y-6 animate-fade-in">
      {/* Compact centered headline with soft radial glow */}
      <div className="relative py-2 sm:py-3 text-center">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-0 -top-6 mx-auto h-32 max-w-xl bg-[radial-gradient(ellipse_at_center,rgba(61,245,138,0.12)_0%,transparent_70%)]"
        />
        <div className="relative z-10 mx-auto max-w-2xl space-y-1.5">
          <h1 className="font-heading text-2xl sm:text-4xl font-bold tracking-tight text-text">
            Circuit Trouble?{' '}
            <span className="text-primary">Call Circuit Doc.</span>
          </h1>
          <p className="text-xs sm:text-sm text-text-muted">
            Your intelligent companion for understanding, diagnosing and solving technical problems.
          </p>
        </div>
      </div>

      {/* Main 3:1 Grid */}
      <div
        id="upload-workspace"
        className="grid grid-cols-1 lg:grid-cols-[3fr_1fr] gap-6 items-start"
      >
        <div className="space-y-4">
          <ChamferPanel
            label={
              isRecoveringPerception
                ? 'PICK UP WHERE YOU LEFT OFF'
                : 'DIAGNOSTIC BENCH'
            }
          >
            <div className="space-y-5">
              {/* Slim progress line */}
              <div className="flex flex-wrap items-center gap-2 text-xs pb-3 border-b border-border">
                <span className="inline-flex items-center gap-1.5 font-medium text-primary">
                  <span className="h-1.5 w-1.5 rounded-full bg-primary" aria-hidden="true" />
                  Upload
                </span>
                <span className="text-text-muted" aria-hidden="true">→</span>
                <span className="text-text-muted">Identify parts</span>
                <span className="text-text-muted" aria-hidden="true">→</span>
                <span className="text-text-muted">Guided checks</span>
              </div>

          {pendingPerceptionSession && (
            <div
              role="status"
              aria-live="polite"
              className="border border-warning bg-warning/10 p-3.5 rounded-sm space-y-2 text-xs"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-warning">
                  Your work is saved — try the photo again
                </span>
                <details className="text-xs">
                  <summary className="cursor-pointer text-text-muted">Session code</summary>
                  <span className="mt-1 block break-all font-mono text-text">{pendingPerceptionSession.session_id}</span>
                </details>
              </div>
              <p className="text-text">
                Your description is saved. Try another clear photo, or enter the circuit details yourself.
              </p>
              <div className="flex flex-wrap items-center gap-2">
                {!manualModeOpen && (
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() => {
                      setError(null)
                      setManualModeOpen(true)
                    }}
                    className="px-2.5 py-1 border border-info text-info hover:bg-info/10 rounded-sm font-semibold disabled:opacity-50"
                  >
                    Enter circuit details instead
                  </button>
                )}
                {onClearPendingPerception && (
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() => {
                      setError(null)
                      setManualModeOpen(false)
                      onClearPendingPerception()
                    }}
                    className="px-2.5 py-1 border border-border text-text-muted hover:text-text hover:bg-surface-raised rounded-sm disabled:opacity-50"
                  >
                    Start over
                  </button>
                )}
              </div>
            </div>
          )}

          {pendingPerceptionSession && manualModeOpen ? (
            <ManualCircuitForm
              sessionId={pendingPerceptionSession.session_id}
              onCancel={() => setManualModeOpen(false)}
              onSubmitted={(res) => {
                setManualModeOpen(false)
                onSessionCreated(
                  res,
                  pendingPerceptionSession.problem_description || problem.trim(),
                  null,
                  { manualMode: true }
                )
              }}
            />
          ) : (
            <form onSubmit={handleSubmit} className="space-y-5" noValidate>
          <div className="space-y-1.5">
            <label className="block text-sm font-medium text-text">
              Circuit photo
            </label>
            <p className="text-xs text-text-muted">
              Choose a clear, well-lit photo showing the whole circuit. PNG, JPEG, or WEBP; up to 10 MB.
            </p>

            {!previewUrl ? (
                <div
                onDragOver={(e) => {
                  e.preventDefault()
                  setDragActive(true)
                }}
                onDragLeave={() => setDragActive(false)}
                onDrop={handleDrop}
                className={`border-2 border-dashed rounded-xl p-6 sm:p-8 text-center transition-all duration-200 ${
                  dragActive
                    ? 'border-primary bg-primary/10 shadow-[0_0_24px_rgba(61,245,138,0.16)]'
                    : 'border-white/10 bg-surface-raised/50 hover:border-primary/40 hover:bg-surface-raised/80'
                }`}
              >
                <Upload className="w-7 h-7 mx-auto mb-2.5 text-primary/80" aria-hidden="true" />
                <p className="text-sm font-medium text-text mb-1">
                  Drop a circuit photo here, or browse
                </p>
                <p className="text-xs text-text-muted mb-4">
                  PNG, JPEG, WEBP, up to 10 MB
                </p>
                <button
                  type="button"
                  disabled={submitting}
                  onClick={() => fileInputRef.current?.click()}
                  className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium border border-primary/40 bg-primary/10 text-primary hover:bg-primary/15 rounded-md transition-colors duration-200 disabled:opacity-50"
                >
                  <Upload className="w-3.5 h-3.5" aria-hidden="true" />
                  Choose a circuit photo
                </button>
              </div>
            ) : (
              <div className="border border-border bg-surface-raised p-3 rounded-sm space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="font-mono text-xs text-text truncate">
                    {selectedFile?.name}{' '}
                    <span className="text-text-muted">
                      ({((selectedFile?.size || 0) / 1024).toFixed(1)} KB)
                    </span>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      disabled={submitting}
                      onClick={() => fileInputRef.current?.click()}
                      className="inline-flex items-center gap-1 px-2 py-1 text-xs border border-border text-text hover:bg-surface rounded-sm disabled:opacity-50"
                    >
                      <RefreshCw className="w-3 h-3" aria-hidden="true" />
                      Replace
                    </button>
                    <button
                      type="button"
                      disabled={submitting}
                      onClick={clearSelectedFile}
                      className="inline-flex items-center gap-1 px-2 py-1 text-xs border border-danger text-danger hover:bg-danger/10 rounded-sm disabled:opacity-50"
                    >
                      <Trash2 className="w-3 h-3" aria-hidden="true" />
                      Remove
                    </button>
                  </div>
                </div>
                <img
                  src={previewUrl}
                  alt="Selected circuit preview"
                  className="max-h-64 w-full object-contain bg-bg border border-border rounded-sm"
                />
              </div>
            )}

            <input
              ref={fileInputRef}
              type="file"
              accept="image/png,image/jpeg,image/webp"
              className="hidden"
              onChange={(e) => handleFileSelection(e.target.files?.[0] || null)}
            />
          </div>

          <div>
            <label
              htmlFor="problem-description"
              className="block text-sm font-medium text-text mb-1"
            >
              What is happening with the circuit?
            </label>
            <textarea
              id="problem-description"
              rows={3}
              maxLength={2000}
              value={problem}
              disabled={submitting || isRecoveringPerception}
              onChange={(e) => setProblem(e.target.value)}
              placeholder="For example: The LED stays off, or it does not blink."
              className="w-full bg-surface-raised border border-border rounded-sm px-3 py-2 text-sm text-text disabled:opacity-70"
            />
            <p className="mt-1 text-xs text-text-muted">Describe what you see or what you expected to happen. Do not include guesses about the cause.</p>
          </div>

          <details className="rounded-md border border-border bg-surface p-3">
            <summary className="cursor-pointer text-sm font-medium text-text">Optional advanced component data</summary>
            <p className="mt-2 text-xs text-text-muted">For structured component specifications only. Most students can leave this blank and review parts after the photo is analyzed.</p>
            <label htmlFor="optional-specs" className="mt-3 block text-sm font-medium text-text">Advanced data (JSON)</label>
            <textarea
              id="optional-specs"
              rows={2}
              value={specsJson}
              disabled={submitting || isRecoveringPerception}
              onChange={(e) => setSpecsJson(e.target.value)}
              placeholder='e.g. {"vcc_volts": 9.0}'
              className="mt-1 w-full bg-surface-raised border border-border rounded-sm px-3 py-2 font-mono text-xs text-text disabled:opacity-70"
            />
          </details>

          {error && (
            <div
              role="alert"
              className="border border-danger bg-danger/10 text-danger p-3 rounded-sm flex items-start gap-2 text-sm"
            >
              <AlertCircle
                className="w-4 h-4 shrink-0 mt-0.5"
                aria-hidden="true"
              />
              <span>{error}</span>
            </div>
          )}

          {submitting ? (
            <LoadingSkeleton
              message="Uploading and analyzing your circuit photo..."
              detail="Identifying visible components and wiring. AI image analysis or server startup can take a few seconds."
              showElapsedHint
            />
          ) : (
            <button
              type="submit"
              disabled={!selectedFile || submitting}
              aria-busy={submitting}
              className="w-full inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded-md bg-primary text-bg font-semibold text-sm shadow-[0_0_16px_rgba(61,245,138,0.16)] hover:brightness-110 transition-all duration-200 disabled:opacity-40 disabled:shadow-none disabled:cursor-not-allowed"
            >
              {isRecoveringPerception ? 'Retry photo analysis' : 'Analyze circuit photo'}
              <ArrowRight className="w-4 h-4" aria-hidden="true" />
            </button>
          )}
            </form>
          )}
        </div>
      </ChamferPanel>

          {/* Slim example row */}
          <div className="rounded-xl border border-border bg-surface px-4 py-3.5 flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-col gap-1 min-w-0">
              <span className="text-xs font-medium text-text">No circuit handy?</span>
              <span className="text-xs text-text-muted">
                Prepared values, not physical measurements.
              </span>
            </div>
            <button
              type="button"
              disabled={demoSubmitting}
              onClick={handleStartDemo}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-md border border-primary/40 bg-primary/10 text-primary hover:bg-primary/15 font-medium text-xs transition-colors duration-200 disabled:opacity-50 shrink-0"
            >
              <Play className="w-3.5 h-3.5" aria-hidden="true" />
              {demoSubmitting ? 'Opening...' : 'Try the NE555 example'}
            </button>
            {demoError && (
              <p role="alert" className="w-full text-xs font-mono text-danger">
                {demoError}
              </p>
            )}
          </div>
        </div>

      <div className="lg:sticky lg:top-20 space-y-6">
        <ChamferPanel label="Recent work">
          <div className="space-y-3">
            {recentSessions.length === 0 ? (
              <p className="text-sm text-text-muted">
                No recent work here yet. Start with a circuit photo or try the example.
              </p>
            ) : (
              <ul className="space-y-2">
                {recentSessions.map((item) => (
                  <li key={item.session_id}>
                    <button
                      type="button"
                      disabled={resumingId !== null}
                      onClick={() => triggerOpenSession(item.session_id)}
                      className="w-full text-left border border-border bg-surface-raised/50 hover:border-info p-3 rounded-sm space-y-1.5 disabled:opacity-50"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-medium text-info truncate">
                          {item.topology.replace(/\bastable\b/i, 'timer')}
                        </span>
                        <SessionStatusBadge status={item.status} />
                      </div>
                      <p className="text-xs text-text line-clamp-2">
                        {item.problem_description}
                      </p>
                    </button>
                  </li>
                ))}
              </ul>
            )}

            <form
              onSubmit={handleResumeSubmit}
              className="pt-3 border-t border-border space-y-2"
            >
              <label
                htmlFor="resume-session-id"
                className="block text-xs text-text-muted"
              >
                Open saved work with its code
              </label>
              <div className="flex gap-2">
                <input
                  id="resume-session-id"
                  type="text"
                  value={resumeId}
                  onChange={(e) => setResumeId(e.target.value)}
                  placeholder="sess_..."
                  className="flex-1 bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-xs text-text"
                />
                <button
                  type="submit"
                  disabled={!resumeId.trim() || resumingId !== null}
                  className="inline-flex items-center gap-1 px-3 py-1.5 text-xs border border-border text-text hover:bg-surface-raised rounded-sm disabled:opacity-50"
                >
                  <FolderOpen className="w-3.5 h-3.5" aria-hidden="true" />
                  Open
                </button>
              </div>
              {resumeError && (
                <p role="alert" className="text-xs font-mono text-danger">
                  {resumeError}
                </p>
              )}
            </form>
          </div>
        </ChamferPanel>
      </div>
    </div>
    </div>
  )
}
