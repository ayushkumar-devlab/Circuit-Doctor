import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { ChamferPanel } from './ChamferPanel'
import { LoadingSkeleton } from './LoadingSkeleton'
import { apiClient } from '../services/api'
import type { AgentAskResponse, AgentCitation } from '../types/api'
import { formatApiErrorMessage } from '../utils/errors'

const SUGGESTED_QUESTIONS = [
  'Why is Pin 4 connected to VCC?',
  'How is the expected frequency calculated?',
  'What should I check if the output is not oscillating?',
] as const

const TOOL_LABELS: Record<string, string> = {
  search_component_knowledge: 'Searched component datasheet and reference notes',
  analyze_circuit: 'Reviewed confirmed circuit components and connections',
  calculate_555_timing: 'Calculated NE555 astable timing values',
  check_pin_connections: 'Checked NE555 pin connections and expected voltages',
  compare_student_observation: 'Compared measurement against expected value',
}

export function getFriendlyToolLabel(toolName: string): string {
  return TOOL_LABELS[toolName] || 'Performed circuit check'
}

export function formatCitationMeta(citation: AgentCitation): string {
  const parts: string[] = []
  if (citation.manufacturer) {
    parts.push(citation.manufacturer)
  }
  if (citation.document_number) {
    parts.push(citation.document_number)
  }
  if (citation.section) {
    parts.push(citation.section)
  }
  if (citation.source_type === 'pdf' && citation.page_number != null) {
    parts.push(`Page ${citation.page_number}`)
  } else if (citation.source_type === 'structured_reference') {
    parts.push('Structured Reference')
  }
  return parts.join(' | ')
}

interface AgentAssistantPanelProps {
  sessionId: string
  missingInformation?: string[]
  onAsk?: (sessionId: string, question: string) => Promise<AgentAskResponse>
}

export function AgentAssistantPanel({
  sessionId,
  missingInformation = [],
  onAsk = (sid, q) => apiClient.askAgent(sid, q),
}: AgentAssistantPanelProps) {
  const [question, setQuestion] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [response, setResponse] = useState<AgentAskResponse | null>(null)
  const [lastQuestion, setLastQuestion] = useState<string | null>(null)

  const inFlightRef = useRef(false)
  const activeSessionRef = useRef(sessionId)

  useEffect(() => {
    activeSessionRef.current = sessionId
    inFlightRef.current = false
    setLoading(false)
    setError(null)
    setResponse(null)
    setLastQuestion(null)
  }, [sessionId])

  const trimmedQuestion = question.trim()
  const canSubmit = trimmedQuestion.length > 0 && !loading

  const handleSubmit = async () => {
    if (!canSubmit || inFlightRef.current) return
    const targetSessionId = sessionId
    const submittedText = trimmedQuestion

    inFlightRef.current = true
    setLoading(true)
    setError(null)

    try {
      const res = await onAsk(targetSessionId, submittedText)
      if (activeSessionRef.current !== targetSessionId) return
      setResponse(res)
      setLastQuestion(submittedText)
    } catch (err) {
      if (activeSessionRef.current !== targetSessionId) return
      setError(
        formatApiErrorMessage(
          err,
          'Could not get an explanation right now. You can continue using the circuit checks above.'
        )
      )
    } finally {
      if (activeSessionRef.current === targetSessionId) {
        inFlightRef.current = false
        setLoading(false)
      }
    }
  }

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      void handleSubmit()
    }
  }

  const visibleResponse =
    response && response.session_id === sessionId ? response : null

  const paragraphs = visibleResponse
    ? visibleResponse.answer
        .split(/\n+/)
        .map((p) => p.trim())
        .filter(Boolean)
    : []

  return (
    <ChamferPanel label="ASK CIRCUIT DOC">
      <div className="space-y-4">
        <p className="text-xs text-text-muted">
          Your intelligent companion for understanding, diagnosing and solving technical problems.
        </p>

        {/* Suggested questions */}
        <div className="flex flex-wrap gap-2">
          {SUGGESTED_QUESTIONS.map((sample) => (
            <button
              key={sample}
              type="button"
              disabled={loading}
              onClick={() => setQuestion(sample)}
              className="text-left text-xs px-2.5 py-1.5 border border-border bg-surface-raised text-text-muted hover:text-text hover:border-info transition-colors disabled:opacity-50"
            >
              {sample}
            </button>
          ))}
        </div>

        {/* Question input */}
        <div className="space-y-2">
          <label htmlFor="agent-question-input" className="sr-only">
            Ask Circuit Doc a question
          </label>
          <textarea
            id="agent-question-input"
            rows={3}
            maxLength={1000}
            value={question}
            disabled={loading}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Ask why a connection is required or what a measurement means..."
            className="w-full bg-surface-raised border border-border px-3 py-2 text-sm text-text placeholder:text-text-muted focus:outline-none focus:border-info disabled:opacity-60 resize-y"
          />
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] font-mono text-text-muted">
              Enter to send | Shift+Enter for new line
            </span>
            <button
              type="button"
              disabled={!canSubmit}
              onClick={() => void handleSubmit()}
              className="px-4 py-1.5 text-xs font-medium border border-primary bg-primary/15 text-primary hover:bg-primary/25 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
            >
              {loading ? 'Asking...' : 'Ask'}
            </button>
          </div>
        </div>

        {/* Loading state */}
        {loading && (
          <LoadingSkeleton
            message="Checking your circuit and reference notes..."
            detail="Reviewing confirmed values and datasheet guidance."
          />
        )}

        {/* Error state */}
        {error && !loading && (
          <div
            role="alert"
            className="border border-danger/60 bg-danger/10 px-3 py-2.5 text-xs text-danger"
          >
            {error}
          </div>
        )}

        {/* Answer area */}
        {visibleResponse && !loading && (
          <div className="space-y-3 border-t border-border pt-3">
            {lastQuestion && (
              <div className="text-xs text-text-muted">
                <span className="font-mono uppercase tracking-wider text-info">
                  Question:{' '}
                </span>
                <span className="text-text">{lastQuestion}</span>
              </div>
            )}

            {visibleResponse.fallback_used && (
              <div className="border border-warning/60 bg-warning/10 px-3 py-2 text-xs text-warning space-y-1">
                <p className="font-medium">
                  AI explanation is currently unavailable. Showing deterministic circuit checks instead.
                </p>
                {visibleResponse.unavailable_reason && (
                  <p className="text-text-muted">{visibleResponse.unavailable_reason}</p>
                )}
              </div>
            )}

            {visibleResponse.needs_clarification && (
              <div className="border border-info/60 bg-info/10 px-3 py-2 text-xs text-info space-y-1">
                <p className="font-medium">More circuit information is needed</p>
                {missingInformation.length > 0 && (
                  <ul className="list-disc list-inside text-text space-y-0.5">
                    {missingInformation.map((item, idx) => (
                      <li key={idx}>{item}</li>
                    ))}
                  </ul>
                )}
              </div>
            )}

            <div className="space-y-2 text-sm text-text leading-relaxed">
              {paragraphs.map((para, idx) => (
                <p key={idx}>{para}</p>
              ))}
            </div>

            {/* Sources */}
            {visibleResponse.citations.length > 0 && (
              <details className="border border-border bg-surface-raised/50 px-3 py-2">
                <summary className="cursor-pointer text-xs font-medium text-text">
                  Sources ({visibleResponse.citations.length})
                </summary>
                <ul className="mt-2 space-y-1.5 text-xs">
                  {visibleResponse.citations.map((cit, idx) => (
                    <li
                      key={`${cit.doc_id}-${idx}`}
                      className="border-l-2 border-info pl-2.5 py-0.5 space-y-0.5"
                    >
                      <div className="text-text font-medium">{cit.title}</div>
                      <div className="font-mono text-[11px] text-text-muted">
                        {formatCitationMeta(cit)}
                      </div>
                    </li>
                  ))}
                </ul>
              </details>
            )}

            {/* Checks performed */}
            {visibleResponse.tool_calls.length > 0 && (
              <details className="border border-border bg-surface-raised/50 px-3 py-2">
                <summary className="cursor-pointer text-xs font-medium text-text-muted">
                  Checks performed ({visibleResponse.tool_calls.length})
                </summary>
                <ul className="mt-2 space-y-1 text-xs">
                  {visibleResponse.tool_calls.map((tc, idx) => (
                    <li
                      key={`${tc.tool_name}-${idx}`}
                      className="flex items-center justify-between gap-2 text-text-muted"
                    >
                      <span>{getFriendlyToolLabel(tc.tool_name)}</span>
                      <span
                        className={`font-mono text-[11px] ${
                          tc.succeeded ? 'text-primary' : 'text-warning'
                        }`}
                      >
                        {tc.succeeded ? 'Completed' : 'Unavailable'}
                      </span>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </div>
        )}
      </div>
    </ChamferPanel>
  )
}
