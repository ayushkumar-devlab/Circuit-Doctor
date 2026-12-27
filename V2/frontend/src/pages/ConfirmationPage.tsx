import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, CheckCircle2, Plus, RefreshCw, Trash2 } from 'lucide-react'
import { ChamferPanel } from '../components/ChamferPanel'
import {
  ClaimTagBadge,
  ManualModeBadge,
  SessionStatusBadge,
} from '../components/Badges'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { WorkflowStepper } from '../components/WorkflowStepper'
import { ApiError, apiClient } from '../services/api'
import type {
  CircuitModel,
  ConfirmSessionResponse,
  SessionDetailResponse,
} from '../types/api'
import { formatApiErrorMessage } from '../utils/errors'
import { formatMeasurementUnit, formatStudentText, isNe555Circuit } from '../utils/formatters'
import { normalizeNE555ComponentNames } from '../utils/templates'

interface ConfirmationPageProps {
  session: SessionDetailResponse
  circuitImageUrl?: string | null
  onConfirmed: (res: ConfirmSessionResponse) => void
}

export function ConfirmationPage({
  session,
  circuitImageUrl = null,
  onConfirmed,
}: ConfirmationPageProps) {
  const submitLockRef = useRef(false)
  const [model, setModel] = useState<CircuitModel>(() =>
    normalizeNE555ComponentNames(
      structuredClone(session.confirmed_circuit ?? session.detected_circuit)
    )
  )
  const [savedConfirmedOnServer, setSavedConfirmedOnServer] = useState(() =>
    Boolean(session.confirmed_circuit)
  )
  const [dialogOpen, setDialogOpen] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setModel(
      normalizeNE555ComponentNames(
        structuredClone(session.confirmed_circuit ?? session.detected_circuit)
      )
    )
    setSavedConfirmedOnServer(Boolean(session.confirmed_circuit))
  }, [session.session_id, session.confirmed_circuit, session.detected_circuit])

  const updateComponent = (
    idx: number,
    patch: Partial<CircuitModel['components'][number]>
  ) => {
    setModel((prev) => {
      const next = [...prev.components]
      next[idx] = { ...next[idx], ...patch }
      return { ...prev, components: next }
    })
  }

  const addComponent = () => {
    setModel((prev) => ({
      ...prev,
      components: [
        ...prev.components,
        {
          name: '',
          kind: '',
          value: null,
          unit: null,
          tolerance_pct: null,
          confidence: 1.0,
          tag: 'STUDENT_ENTERED',
        },
      ],
    }))
  }

  const removeComponent = (idx: number) => {
    setModel((prev) => ({
      ...prev,
      components: prev.components.filter((_, i) => i !== idx),
    }))
  }

  const updateConnection = (
    idx: number,
    patch: Partial<CircuitModel['connections'][number]>
  ) => {
    setModel((prev) => {
      const next = [...prev.connections]
      next[idx] = { ...next[idx], ...patch }
      return { ...prev, connections: next }
    })
  }

  const addConnection = () => {
    setModel((prev) => ({
      ...prev,
      connections: [
        ...prev.connections,
        {
          from_node: '',
          to_node: '',
          tag: 'STUDENT_ENTERED',
          notes: '',
        },
      ],
    }))
  }

  const removeConnection = (idx: number) => {
    setModel((prev) => ({
      ...prev,
      connections: prev.connections.filter((_, i) => i !== idx),
    }))
  }

  const handleConfirm = async (forceManualOnly = false) => {
    if (submitLockRef.current || submitting) return
    const trimmedVariant = model.variant.trim()
    const trimmedTopology = model.topology.trim()
    if (!trimmedTopology || !trimmedVariant) {
      setError('Enter the circuit type and main chip or part before continuing. If you cannot identify the chip, enter “Unknown” rather than guessing.')
      return
    }
    if (model.components.some((component) => !component.name.trim() || !component.kind.trim())) {
      setError('Enter a name and type for each part, or remove any blank part row.')
      return
    }
    if (model.connections.some((connection) => !connection.from_node.trim() || !connection.to_node.trim())) {
      setError('For each wire you add, enter both ends. Remove any blank wire row.')
      return
    }
    if (model.vcc_volts != null && (!Number.isFinite(model.vcc_volts) || model.vcc_volts < 0.1 || model.vcc_volts > 50)) {
      setError('Power supply voltage must be between 0.1 and 50 V, or leave it blank if unknown.')
      return
    }
    if (model.vcc_tolerance_pct != null && (!Number.isFinite(model.vcc_tolerance_pct) || model.vcc_tolerance_pct < 0 || model.vcc_tolerance_pct > 99)) {
      setError('Power supply tolerance must be between 0 and 99%.')
      return
    }
    submitLockRef.current = true
    setError(null)
    setSubmitting(true)
    const useManualOnly =
      forceManualOnly || session.diagnostic_mode === 'manual_only'
    try {
      const res = await apiClient.confirmSession(session.session_id, {
        circuit_model: {
          ...model,
          topology: trimmedTopology,
          variant: trimmedVariant,
          confirmed_by_student: false,
        },
        manual_only: useManualOnly,
      })
      setDialogOpen(false)
      onConfirmed(res)
    } catch (err) {
      setDialogOpen(false)
      if (
        err instanceof ApiError &&
        (err.status === 503 || err.status === 504 || err.status === 502)
      ) {
        setSavedConfirmedOnServer(true)
      }
      setError(formatApiErrorMessage(err, 'Could not save these circuit details. Please try again.'))
    } finally {
      submitLockRef.current = false
      setSubmitting(false)
    }
  }

  const inputsLocked = submitting || savedConfirmedOnServer
  const isManualSource = session.circuit_source === 'student_manual'
  const isManualMode = session.diagnostic_mode === 'manual_only'
  const isDemo = session.circuit_source === 'demo_example'

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <WorkflowStepper current={session.workflow_step} />
        <div className="flex flex-wrap items-center gap-2">
          {isManualMode && <ManualModeBadge />}
          <SessionStatusBadge status={session.status} />
        </div>
      </div>

      {savedConfirmedOnServer ? (
        <div
          role="status"
          aria-live="polite"
          className="border border-warning bg-warning/10 p-4 rounded-sm flex items-start gap-3"
        >
          <AlertTriangle
            className="w-5 h-5 text-warning shrink-0 mt-0.5"
            aria-hidden="true"
          />
          <div className="text-sm space-y-1">
            <p className="font-semibold text-warning">
              Circuit details saved — retry the checks
            </p>
            <p className="text-text-muted">
              Your circuit details are saved. Retry to create the first check without entering the information again.
            </p>
          </div>
        </div>
      ) : (
        <div className="border border-warning bg-warning/10 p-4 rounded-sm flex items-start gap-3">
          <AlertTriangle
            className="w-5 h-5 text-warning shrink-0 mt-0.5"
            aria-hidden="true"
          />
          <div className="text-sm">
            <h2 className="font-semibold text-warning">
              {isDemo
                ? 'Review the NE555 example circuit'
                : isManualSource
                ? 'Check the circuit details you entered'
                : 'Please check the circuit details'}
            </h2>
            <p className="text-text-muted mt-0.5">
              {isDemo
                ? 'Review the prepared 5 V circuit, component values, and all 12 connections. The timing values below are calculated examples, not measurements from physical hardware.'
                : isManualSource
                ? 'Review the parts, values, and connections you entered. Correct anything that does not match your circuit before starting the checks.'
                : 'Check the parts, values, and connections found in the photo. Correct anything that is missing or does not match your circuit before continuing.'}
            </p>
          </div>
        </div>
      )}

      {circuitImageUrl && (
        <ChamferPanel label="YOUR CIRCUIT PHOTO">
          <img
            src={circuitImageUrl}
            alt="Uploaded circuit for confirmation"
            className="max-h-64 w-full object-contain bg-bg border border-border rounded-sm"
          />
        </ChamferPanel>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <ChamferPanel label="CIRCUIT TYPE AND POWER" accentBorder="warning">
          <div className="space-y-4">
            <div>
              <label
                htmlFor="conf-topology"
                className="block text-xs text-text-muted mb-1"
              >
                Circuit type
              </label>
              <input
                id="conf-topology"
                type="text"
                value={model.topology}
                disabled={inputsLocked}
                onChange={(e) =>
                  setModel((p) => ({ ...p, topology: e.target.value }))
                }
                placeholder="e.g. repeating timer"
                aria-describedby="conf-topology-help"
                className="w-full bg-surface-raised border border-border rounded-sm px-3 py-1.5 text-sm text-text"
              />
              <p id="conf-topology-help" className="mt-1 text-xs text-text-muted">The circuit’s general purpose or arrangement, if known.</p>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div>
                <label
                  htmlFor="conf-variant"
                  className="block text-xs text-text-muted mb-1"
                >
                  Main chip or part
                </label>
                <input
                  id="conf-variant"
                  type="text"
                  value={model.variant}
                  disabled={inputsLocked}
                  onChange={(e) =>
                    setModel((p) => ({ ...p, variant: e.target.value }))
                  }
                  placeholder="e.g. NE555"
                  aria-describedby="conf-variant-help"
                  className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text"
                />
                <p id="conf-variant-help" className="mt-1 text-xs text-text-muted">Usually printed on the largest chip. Enter “Unknown” if unreadable.</p>
              </div>

              <div>
                <label
                  htmlFor="conf-vcc"
                  className="block text-xs text-text-muted mb-1"
                >
                  Power supply voltage (V)
                </label>
                <input
                  id="conf-vcc"
                  type="number"
                  step="any"
                  min="0.1"
                  max="50"
                  value={model.vcc_volts ?? ''}
                  disabled={inputsLocked}
                  onChange={(e) =>
                    setModel((p) => ({
                      ...p,
                      vcc_volts: e.target.value ? Number(e.target.value) : null,
                    }))
                  }
                  placeholder="e.g. 9.0"
                  aria-describedby="conf-vcc-help"
                  className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text tabular-nums"
                />
                <p id="conf-vcc-help" className="mt-1 text-xs text-text-muted">Use the value printed on the power source; do not guess.</p>
              </div>

              <div>
                <label
                  htmlFor="conf-vcc-tol"
                  className="block text-xs text-text-muted mb-1"
                >
                  Power supply tolerance (optional, ±%)
                </label>
                <input
                  id="conf-vcc-tol"
                  type="number"
                  step="any"
                  min="0"
                  max="99"
                  value={model.vcc_tolerance_pct ?? ''}
                  disabled={inputsLocked}
                  onChange={(e) =>
                    setModel((p) => ({
                      ...p,
                      vcc_tolerance_pct: e.target.value
                        ? Number(e.target.value)
                        : null,
                    }))
                  }
                  placeholder="Optional"
                  className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text tabular-nums"
                />
              </div>
            </div>

            {(model.variant.trim().toUpperCase() === 'UNKNOWN' ||
              model.vcc_volts === null ||
              model.vcc_volts === undefined) && (
              <div className="border border-info/40 bg-info/10 p-2.5 rounded-sm text-xs text-text-muted">
                Specify the timer IC (for example <span className="font-mono text-text">NE555</span>) and supply voltage (for example <span className="font-mono text-text">5</span> V) to enable reference checks.
              </div>
            )}

            {model.missing_info.length > 0 && (
              <div className="border border-warning/50 bg-warning/5 p-3 rounded-sm space-y-1">
                <div className="font-display text-xs uppercase text-warning">
                  Missing Information
                </div>
                <ul className="list-disc list-inside text-xs text-text space-y-0.5">
                  {model.missing_info.map((m, idx) => (
                    <li key={idx}>{formatStudentText(m, { isNe555: isNe555Circuit(model) })}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </ChamferPanel>

        <ChamferPanel
          label="CHECK THE WIRING"
          rightSlot={
            <button
              type="button"
              disabled={inputsLocked}
              onClick={addConnection}
              className="inline-flex items-center gap-1 px-2 py-1 text-xs border border-info text-info hover:bg-info/10 rounded-sm disabled:opacity-50"
            >
              <Plus className="w-3 h-3" aria-hidden="true" />
              Add connection
            </button>
          }
        >
          <p className="mb-3 text-xs text-text-muted">
            Check each wire against your circuit. Endpoints use labels like <span className="font-mono">NE555.pin_8</span> for chip pin 8 and <span className="font-mono">VCC</span> for the positive power rail. Leave a connection uncertain if you cannot verify it.
          </p>
          {model.connections.length === 0 ? (
            <p className="text-sm text-text-muted">No wires were identified in the photo. Add only connections you can confirm.</p>
          ) : (
            <ul className="space-y-2 max-h-80 overflow-y-auto pr-1">
              {model.connections.map((conn, idx) => (
                <li
                  key={idx}
                  className="border border-border bg-surface-raised/50 p-2.5 rounded-sm space-y-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 flex-1 min-w-0">
                      <input
                        type="text"
                        aria-label={`Connection ${idx + 1} from`}
                        value={conn.from_node}
                        disabled={inputsLocked}
                        onChange={(e) =>
                          updateConnection(idx, { from_node: e.target.value })
                        }
                        placeholder="From (e.g. NE555.pin_8)"
                        className="min-w-0 flex-1 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text"
                      />
                      <span className="font-mono text-xs text-text-muted">→</span>
                      <input
                        type="text"
                        aria-label={`Connection ${idx + 1} to`}
                        value={conn.to_node}
                        disabled={inputsLocked}
                        onChange={(e) =>
                          updateConnection(idx, { to_node: e.target.value })
                        }
                        placeholder="To (e.g. VCC)"
                        className="min-w-0 flex-1 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text"
                      />
                    </div>
                    <div className="flex items-center gap-1.5">
                      <ClaimTagBadge tag={conn.tag} />
                      <button
                        type="button"
                        disabled={inputsLocked}
                        aria-label={`Remove connection ${idx + 1}`}
                        onClick={() => removeConnection(idx)}
                        className="p-1 text-danger hover:bg-danger/10 rounded-sm disabled:opacity-50"
                      >
                        <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                      </button>
                    </div>
                  </div>
                  <input
                    type="text"
                    aria-label={`Connection ${idx + 1} notes`}
                    value={conn.notes || ''}
                    disabled={inputsLocked}
                    placeholder="Optional note, e.g. wire color"
                    onChange={(e) =>
                      updateConnection(idx, { notes: e.target.value || null })
                    }
                    className="w-full bg-surface-raised border border-border rounded-sm px-2 py-1 text-xs text-text-muted"
                  />
                </li>
              ))}
            </ul>
          )}
        </ChamferPanel>
      </div>

      {isDemo && session.software_analysis && (
        <ChamferPanel
          label="CALCULATED NE555 TIMING EXAMPLE"
          rightSlot={
            <span className="px-2 py-0.5 text-[10px] font-mono uppercase border border-info/50 bg-info/10 text-info rounded-sm">
              Calculated — Not Hardware Measurements
            </span>
          }
        >
          {session.software_analysis.supported ? (
            <div className="space-y-3 text-xs">
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
                <div>
                  <div className="text-text-muted">Frequency</div>
                  <div className="font-mono text-primary">
                    {session.software_analysis.frequency_hz} Hz
                  </div>
                </div>
                <div>
                  <div className="text-text-muted">Period</div>
                  <div className="font-mono text-text">
                    {((session.software_analysis.period_s ?? 0) * 1000).toFixed(2)} ms
                  </div>
                </div>
                <div>
                  <div className="text-text-muted">HIGH time</div>
                  <div className="font-mono text-text">
                    {((session.software_analysis.t_high_s ?? 0) * 1000).toFixed(2)} ms
                  </div>
                </div>
                <div>
                  <div className="text-text-muted">LOW time</div>
                  <div className="font-mono text-text">
                    {((session.software_analysis.t_low_s ?? 0) * 1000).toFixed(2)} ms
                  </div>
                </div>
                <div>
                  <div className="text-text-muted">Duty cycle</div>
                  <div className="font-mono text-text">
                    {session.software_analysis.output_waveform_duty_cycle}%
                  </div>
                </div>
              </div>
              <p className="text-text-muted">{session.software_analysis.notes}</p>
            </div>
          ) : (
            <p className="text-xs text-text-muted">
              {session.software_analysis.notes}
            </p>
          )}
        </ChamferPanel>
      )}

      <ChamferPanel
        label="PARTS FOUND IN THE PHOTO"
        rightSlot={
          <button
            type="button"
            disabled={inputsLocked}
            onClick={addComponent}
            className="inline-flex items-center gap-1 px-2.5 py-1 text-xs border border-info text-info hover:bg-info/10 rounded-sm disabled:opacity-50"
          >
            <Plus className="w-3.5 h-3.5" aria-hidden="true" />
            Add part
          </button>
        }
      >
        {model.components.length === 0 ? (
          <p className="text-sm text-text-muted">No parts were found in the photo. Add only parts you can identify.</p>
        ) : (
          <div className="space-y-3">
            {model.components.map((comp, idx) => (
              <article key={idx} className="rounded-md border border-border bg-surface p-3">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                  <ClaimTagBadge tag={comp.tag} />
                  <span className="text-xs text-text-muted">Photo match confidence: {(comp.confidence * 100).toFixed(0)}%</span>
                  <button type="button" disabled={inputsLocked} aria-label={`Remove ${comp.name || `part ${idx + 1}`}`} onClick={() => removeComponent(idx)} className="p-1 text-danger hover:bg-danger/10 rounded-sm disabled:opacity-50">
                    <Trash2 className="h-4 w-4" aria-hidden="true" />
                  </button>
                </div>
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
                  <label className="text-xs text-text-muted">Name (e.g. R1)
                    <input type="text" aria-label={`Component ${idx + 1} name`} value={comp.name} disabled={inputsLocked} onChange={(e) => updateComponent(idx, { name: e.target.value })} placeholder="R1" className="mt-1 w-full bg-surface-raised border border-border rounded-sm px-2 py-1.5 font-mono text-sm text-text" />
                  </label>
                  <label className="text-xs text-text-muted">Part type
                    <input type="text" aria-label={`Component ${idx + 1} kind`} value={comp.kind} disabled={inputsLocked} onChange={(e) => updateComponent(idx, { kind: e.target.value })} placeholder="e.g. resistor" className="mt-1 w-full bg-surface-raised border border-border rounded-sm px-2 py-1.5 text-sm text-text" />
                  </label>
                  <label className="text-xs text-text-muted">Value
                    <input type="number" step="any" aria-label={`Component ${idx + 1} value`} value={comp.value ?? ''} disabled={inputsLocked} onChange={(e) => updateComponent(idx, { value: e.target.value ? Number(e.target.value) : null })} placeholder="e.g. 10" className="mt-1 w-full bg-surface-raised border border-border rounded-sm px-2 py-1.5 font-mono text-sm text-text tabular-nums" />
                  </label>
                  <label className="text-xs text-text-muted">Unit
                    <select aria-label={`Component ${idx + 1} unit`} value={comp.unit ?? ''} disabled={inputsLocked} onChange={(e) => updateComponent(idx, { unit: e.target.value || null })} className="mt-1 w-full bg-surface-raised border border-border rounded-sm px-2 py-1.5 font-mono text-sm text-text">
                      <option value="">Choose unit</option>
                      {['Ohm', 'kOhm', 'MOhm', 'uF', 'nF', 'V', 'mA', 'Hz'].map((unit) => <option key={unit} value={unit}>{formatMeasurementUnit(unit)}</option>)}
                    </select>
                  </label>
                  <label className="text-xs text-text-muted">Tolerance (optional, ±%)
                    <input type="number" step="any" min="0" max="100" aria-label={`Component ${idx + 1} tolerance`} value={comp.tolerance_pct ?? ''} disabled={inputsLocked} onChange={(e) => updateComponent(idx, { tolerance_pct: e.target.value ? Number(e.target.value) : null })} placeholder="e.g. 5" className="mt-1 w-full bg-surface-raised border border-border rounded-sm px-2 py-1.5 font-mono text-sm text-text tabular-nums" />
                  </label>
                </div>
              </article>
            ))}
          </div>
        )}
      </ChamferPanel>

      {error && (
        <div
          role="alert"
          className="border border-danger bg-danger/10 text-danger p-3 rounded-sm text-sm font-mono"
        >
          {error}
        </div>
      )}

      {submitting ? (
        <LoadingSkeleton
          message="Saving confirmed circuit and preparing checks..."
          detail={
            isManualMode || isDemo
              ? 'Generating deterministic checks from your confirmed circuit.'
              : 'Generating initial hypotheses and your first circuit check.'
          }
          showElapsedHint
        />
      ) : (
        <div className="flex flex-wrap justify-end gap-3">
          {savedConfirmedOnServer ? (
            <>
              <button
                type="button"
                disabled={submitting}
                aria-busy={submitting}
                onClick={() => handleConfirm(true)}
                className="px-4 py-2.5 border border-warning text-warning hover:bg-warning/10 font-semibold text-sm rounded-sm disabled:opacity-40"
              >
                Continue with Manual Entry
              </button>
              <button
                type="button"
                disabled={submitting}
                aria-busy={submitting}
                onClick={() => handleConfirm(false)}
                className="chamfer inline-flex items-center gap-2 px-5 py-2.5 bg-primary text-bg font-semibold text-sm hover:opacity-90 disabled:opacity-40 disabled:cursor-not-allowed"
              >
                <RefreshCw className="w-4 h-4" aria-hidden="true" />
                Retry creating the first check
              </button>
            </>
          ) : isManualMode ? (
            <button
              type="button"
              disabled={submitting}
              aria-busy={submitting}
              onClick={() => setDialogOpen(true)}
              className="chamfer inline-flex items-center gap-2 px-5 py-2.5 bg-primary text-bg font-semibold text-sm hover:opacity-90 disabled:opacity-40 disabled:cursor-not-allowed"
            >
              <CheckCircle2 className="w-4 h-4" aria-hidden="true" />
              {isDemo
                ? 'Confirm example and start checks'
                : 'Confirm details and start checks'}
            </button>
          ) : (
            <>
              <button
                type="button"
                disabled={submitting}
                aria-busy={submitting}
                onClick={() => handleConfirm(true)}
                className="px-4 py-2.5 border border-border text-text hover:bg-surface-raised text-sm rounded-sm disabled:opacity-40"
              >
                Continue with manual checks
              </button>
              <button
                type="button"
                disabled={submitting}
                aria-busy={submitting}
                onClick={() => setDialogOpen(true)}
                className="chamfer inline-flex items-center gap-2 px-5 py-2.5 bg-primary text-bg font-semibold text-sm hover:opacity-90 disabled:opacity-40 disabled:cursor-not-allowed"
              >
                <CheckCircle2 className="w-4 h-4" aria-hidden="true" />
                Confirm details and start checks
              </button>
            </>
          )}
        </div>
      )}

      <ConfirmDialog
        open={dialogOpen}
        title="Start the circuit checks?"
        description={
          isDemo
            ? 'The example circuit is ready for its checks. Its timing values are calculated examples, not physical measurements.'
            : isManualMode
            ? 'Your entered circuit details will be saved for these checks. You can review the results afterward.'
            : 'These circuit details will be used to calculate reference values and guide the checks. Review them before continuing.'
        }
        confirmLabel={
          isDemo
            ? 'Start example checks'
            : isManualMode
              ? 'Start checks'
              : 'Start checks'
        }
        busy={submitting}
        onConfirm={() => handleConfirm(isManualMode)}
        onCancel={() => setDialogOpen(false)}
      />
    </div>
  )
}
