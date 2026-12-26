import { useRef, useState, type FormEvent } from 'react'
import { AlertCircle, ArrowRight, Plus, Trash2 } from 'lucide-react'
import { apiClient } from '../services/api'
import type {
  CircuitConnection,
  CircuitModel,
  ComponentSpec,
  CreateSessionResponse,
} from '../types/api'
import { formatApiErrorMessage } from '../utils/errors'
import { formatMeasurementUnit } from '../utils/formatters'
import { NE555_ASTABLE_EXAMPLE_TEMPLATE } from '../utils/templates'

interface ManualCircuitFormProps {
  sessionId: string
  onSubmitted: (res: CreateSessionResponse) => void
  onCancel: () => void
}

const DEFAULT_COMPONENTS: ComponentSpec[] = [
  {
    name: 'NE555',
    kind: 'IC',
    value: null,
    unit: null,
    tolerance_pct: null,
    confidence: 1.0,
    tag: 'STUDENT_ENTERED',
  },
  {
    name: 'R1',
    kind: 'resistor',
    value: 1,
    unit: 'kOhm',
    tolerance_pct: 5,
    confidence: 1.0,
    tag: 'STUDENT_ENTERED',
  },
  {
    name: 'R2',
    kind: 'resistor',
    value: 10,
    unit: 'kOhm',
    tolerance_pct: 5,
    confidence: 1.0,
    tag: 'STUDENT_ENTERED',
  },
  {
    name: 'C1',
    kind: 'capacitor',
    value: 10,
    unit: 'uF',
    tolerance_pct: 10,
    confidence: 1.0,
    tag: 'STUDENT_ENTERED',
  },
]

export function ManualCircuitForm({
  sessionId,
  onSubmitted,
  onCancel,
}: ManualCircuitFormProps) {
  const submitLockRef = useRef(false)
  const [topology, setTopology] = useState('NE555 astable')
  const [variant, setVariant] = useState('NE555')
  const [vccVolts, setVccVolts] = useState('9.0')
  const [vccTolerancePct, setVccTolerancePct] = useState('5')
  const [components, setComponents] = useState<ComponentSpec[]>(() =>
    structuredClone(DEFAULT_COMPONENTS)
  )
  const [connections, setConnections] = useState<CircuitConnection[]>([
    { from_node: 'NE555.pin_1', to_node: 'GND', tag: 'STUDENT_ENTERED', notes: '' },
    { from_node: 'NE555.pin_8', to_node: 'VCC', tag: 'STUDENT_ENTERED', notes: '' },
  ])
  const [missingNotes, setMissingNotes] = useState('')
  const [templateLoaded, setTemplateLoaded] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const handleLoadExample = () => {
    setError(null)
    setTopology(NE555_ASTABLE_EXAMPLE_TEMPLATE.topology)
    setVariant(NE555_ASTABLE_EXAMPLE_TEMPLATE.variant)
    setVccVolts(String(NE555_ASTABLE_EXAMPLE_TEMPLATE.vcc_volts))
    setVccTolerancePct(
      NE555_ASTABLE_EXAMPLE_TEMPLATE.vcc_tolerance_pct !== null
        ? String(NE555_ASTABLE_EXAMPLE_TEMPLATE.vcc_tolerance_pct)
        : ''
    )
    setComponents(structuredClone(NE555_ASTABLE_EXAMPLE_TEMPLATE.components))
    setConnections(structuredClone(NE555_ASTABLE_EXAMPLE_TEMPLATE.connections))
    setTemplateLoaded(true)
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (submitLockRef.current || submitting) return
    setError(null)

    if (!topology.trim() || !variant.trim()) {
      setError('Circuit topology and IC variant are required.')
      return
    }
    if (components.length === 0) {
      setError('Add at least one component before continuing.')
      return
    }

    const parsedVcc = vccVolts.trim() ? Number(vccVolts.trim()) : null
    const parsedVccTol = vccTolerancePct.trim()
      ? Number(vccTolerancePct.trim())
      : null

    const model: CircuitModel = {
      topology: topology.trim(),
      variant: variant.trim(),
      vcc_volts: parsedVcc,
      vcc_tolerance_pct: parsedVccTol,
      components,
      connections,
      missing_info: missingNotes
        .split('\n')
        .map((line) => line.trim())
        .filter(Boolean),
      confirmed_by_student: false,
    }

    submitLockRef.current = true
    setSubmitting(true)
    try {
      const res = await apiClient.submitManualCircuit(sessionId, {
        circuit_model: model,
      })
      onSubmitted(res)
    } catch (err) {
      setError(
        formatApiErrorMessage(err, 'Failed to save manual circuit model.')
      )
    } finally {
      submitLockRef.current = false
      setSubmitting(false)
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4 border border-info/50 bg-surface-raised/30 p-4 rounded-sm" noValidate>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-info">
            Manual Circuit Entry
          </h3>
          <p className="text-xs text-text-muted">
            Student-entered items are tagged <span className="font-mono text-info">STUDENT ENTERED</span>{' '}
            (or <span className="font-mono text-warning">ASSUMED</span> when marked uncertain).
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={submitting}
            onClick={handleLoadExample}
            className="px-2.5 py-1 text-xs border border-primary text-primary hover:bg-primary/10 rounded-sm font-semibold disabled:opacity-50"
          >
            Load Example Circuit
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={onCancel}
            className="px-2.5 py-1 text-xs border border-border text-text-muted hover:text-text rounded-sm disabled:opacity-50"
          >
            Back to Image Retry
          </button>
        </div>
      </div>

      {templateLoaded && (
        <div
          role="status"
          className="border border-primary/50 bg-primary/10 px-3 py-2 rounded-sm text-xs text-text"
        >
          <strong className="text-primary">Example Circuit Loaded (Student-Editable):</strong>{' '}
          NE555 astable circuit (5 V, R1=10 kΩ, R2=47 kΩ, C1=10 µF, C2=10 nF, 12 connections).
          Review and edit any value or connection to match your actual circuit before submitting.
        </div>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <div>
          <label htmlFor="man-topology" className="block text-xs text-text-muted mb-1">
            Topology
          </label>
          <input
            id="man-topology"
            type="text"
            value={topology}
            disabled={submitting}
            onChange={(e) => setTopology(e.target.value)}
            className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 text-sm text-text"
          />
        </div>
        <div>
          <label htmlFor="man-variant" className="block text-xs text-text-muted mb-1">
            IC / Variant
          </label>
          <input
            id="man-variant"
            type="text"
            value={variant}
            disabled={submitting}
            onChange={(e) => setVariant(e.target.value)}
            className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text"
          />
        </div>
        <div>
          <label htmlFor="man-vcc" className="block text-xs text-text-muted mb-1">
            Supply voltage (V)
          </label>
          <input
            id="man-vcc"
            type="number"
            step="any"
            value={vccVolts}
            disabled={submitting}
            onChange={(e) => setVccVolts(e.target.value)}
            className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text tabular-nums"
          />
        </div>
        <div>
          <label htmlFor="man-vcc-tol" className="block text-xs text-text-muted mb-1">
            Supply tolerance (±%)
          </label>
          <input
            id="man-vcc-tol"
            type="number"
            step="any"
            value={vccTolerancePct}
            disabled={submitting}
            onChange={(e) => setVccTolerancePct(e.target.value)}
            placeholder="Optional"
            className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text tabular-nums"
          />
        </div>
      </div>

      {/* Components */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium text-text">Components</span>
          <button
            type="button"
            disabled={submitting}
            onClick={() =>
              setComponents((prev) => [
                ...prev,
                {
                  name: `R${prev.length + 1}`,
                  kind: 'resistor',
                  value: null,
                  unit: 'kOhm',
                  tolerance_pct: null,
                  confidence: 1.0,
                  tag: 'STUDENT_ENTERED',
                },
              ])
            }
            className="inline-flex items-center gap-1 px-2 py-1 text-xs border border-info text-info hover:bg-info/10 rounded-sm disabled:opacity-50"
          >
            <Plus className="w-3 h-3" aria-hidden="true" />
            Add Component
          </button>
        </div>

        <div className="space-y-2">
          {components.map((c, idx) => (
            <div
              key={idx}
              className="grid grid-cols-2 sm:grid-cols-3 xl:grid-cols-[1fr_1fr_90px_80px_70px_auto_auto] gap-2 items-center border border-border bg-surface p-2 rounded-sm"
            >
              <input
                type="text"
                aria-label={`Manual component ${idx + 1} name`}
                value={c.name}
                disabled={submitting}
                onChange={(e) =>
                  setComponents((p) =>
                    p.map((x, i) => (i === idx ? { ...x, name: e.target.value } : x))
                  )
                }
                placeholder="Name"
                className="min-w-0 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text"
              />
              <input
                type="text"
                aria-label={`Manual component ${idx + 1} kind`}
                value={c.kind}
                disabled={submitting}
                onChange={(e) =>
                  setComponents((p) =>
                    p.map((x, i) => (i === idx ? { ...x, kind: e.target.value } : x))
                  )
                }
                placeholder="Kind"
                className="min-w-0 bg-surface-raised border border-border rounded-sm px-2 py-1 text-xs text-text"
              />
              <input
                type="number"
                step="any"
                aria-label={`Manual component ${idx + 1} value`}
                value={c.value ?? ''}
                disabled={submitting}
                onChange={(e) =>
                  setComponents((p) =>
                    p.map((x, i) =>
                      i === idx
                        ? { ...x, value: e.target.value ? Number(e.target.value) : null }
                        : x
                    )
                  )
                }
                placeholder="Value"
                className="min-w-0 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text tabular-nums"
              />
              <select
                aria-label={`Manual component ${idx + 1} unit`}
                value={c.unit ?? ''}
                disabled={submitting}
                onChange={(e) =>
                  setComponents((p) =>
                    p.map((x, i) =>
                      i === idx ? { ...x, unit: e.target.value || null } : x
                    )
                  )
                }
                className="min-w-0 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text"
              >
                <option value="">Unit</option>
                {['Ohm', 'kOhm', 'MOhm', 'uF', 'nF', 'V', 'mA', 'Hz'].map((unit) => (
                  <option key={unit} value={unit}>
                    {formatMeasurementUnit(unit)}
                  </option>
                ))}
              </select>
              <input
                type="number"
                step="any"
                aria-label={`Manual component ${idx + 1} tolerance`}
                value={c.tolerance_pct ?? ''}
                disabled={submitting}
                onChange={(e) =>
                  setComponents((p) =>
                    p.map((x, i) =>
                      i === idx
                        ? {
                            ...x,
                            tolerance_pct: e.target.value ? Number(e.target.value) : null,
                          }
                        : x
                    )
                  )
                }
                placeholder="Tol%"
                className="min-w-0 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text tabular-nums"
              />
              <label className="inline-flex items-center gap-1 text-xs text-warning whitespace-nowrap">
                <input
                  type="checkbox"
                  checked={c.tag === 'ASSUMED'}
                  disabled={submitting}
                  onChange={(e) =>
                    setComponents((p) =>
                      p.map((x, i) =>
                        i === idx
                          ? { ...x, tag: e.target.checked ? 'ASSUMED' : 'STUDENT_ENTERED' }
                          : x
                      )
                    )
                  }
                />
                Uncertain
              </label>
              <button
                type="button"
                disabled={submitting}
                aria-label={`Remove manual component ${idx + 1}`}
                onClick={() =>
                  setComponents((p) => p.filter((_, i) => i !== idx))
                }
                className="p-1 text-danger hover:bg-danger/10 rounded-sm justify-self-end disabled:opacity-50"
              >
                <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            </div>
          ))}
        </div>
      </div>

      {/* Explicit Connections */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium text-text">Explicit Connections</span>
          <button
            type="button"
            disabled={submitting}
            onClick={() =>
              setConnections((prev) => [
                ...prev,
                { from_node: 'NE555.pin_2', to_node: 'NE555.pin_6', tag: 'STUDENT_ENTERED', notes: '' },
              ])
            }
            className="inline-flex items-center gap-1 px-2 py-1 text-xs border border-info text-info hover:bg-info/10 rounded-sm disabled:opacity-50"
          >
            <Plus className="w-3 h-3" aria-hidden="true" />
            Add Connection
          </button>
        </div>
        <div className="space-y-2">
          {connections.map((conn, idx) => (
            <div
              key={idx}
              className="grid grid-cols-1 sm:grid-cols-[1fr_1fr_auto_auto] gap-2 items-center border border-border bg-surface p-2 rounded-sm"
            >
              <input
                type="text"
                aria-label={`Manual connection ${idx + 1} from`}
                value={conn.from_node}
                disabled={submitting}
                onChange={(e) =>
                  setConnections((p) =>
                    p.map((x, i) => (i === idx ? { ...x, from_node: e.target.value } : x))
                  )
                }
                placeholder="e.g. NE555.pin_1"
                className="bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text"
              />
              <input
                type="text"
                aria-label={`Manual connection ${idx + 1} to`}
                value={conn.to_node}
                disabled={submitting}
                onChange={(e) =>
                  setConnections((p) =>
                    p.map((x, i) => (i === idx ? { ...x, to_node: e.target.value } : x))
                  )
                }
                placeholder="e.g. GND"
                className="bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text"
              />
              <label className="inline-flex items-center gap-1 text-xs text-warning whitespace-nowrap">
                <input
                  type="checkbox"
                  checked={conn.tag === 'ASSUMED'}
                  disabled={submitting}
                  onChange={(e) =>
                    setConnections((p) =>
                      p.map((x, i) =>
                        i === idx
                          ? { ...x, tag: e.target.checked ? 'ASSUMED' : 'STUDENT_ENTERED' }
                          : x
                      )
                    )
                  }
                />
                Uncertain
              </label>
              <button
                type="button"
                disabled={submitting}
                aria-label={`Remove manual connection ${idx + 1}`}
                onClick={() =>
                  setConnections((p) => p.filter((_, i) => i !== idx))
                }
                className="p-1 text-danger hover:bg-danger/10 rounded-sm justify-self-end disabled:opacity-50"
              >
                <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            </div>
          ))}
        </div>
      </div>

      <div>
        <label htmlFor="man-missing" className="block text-xs text-text-muted mb-1">
          Uncertain or Missing Information Notes (one per line, optional)
        </label>
        <textarea
          id="man-missing"
          rows={2}
          value={missingNotes}
          disabled={submitting}
          onChange={(e) => setMissingNotes(e.target.value)}
          className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 text-xs text-text"
        />
      </div>

      {error && (
        <div
          role="alert"
          className="border border-danger bg-danger/10 text-danger p-3 rounded-sm flex items-start gap-2 text-sm"
        >
          <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}

      <div className="flex justify-end">
        <button
          type="submit"
          disabled={submitting}
          aria-busy={submitting}
          className="chamfer inline-flex items-center gap-2 px-4 py-2 bg-primary text-bg font-semibold text-sm hover:opacity-90 disabled:opacity-40"
        >
          Save Manual Circuit &amp; Review
          <ArrowRight className="w-4 h-4" aria-hidden="true" />
        </button>
      </div>
    </form>
  )
}
