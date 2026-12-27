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

export function ManualCircuitForm({
  sessionId,
  onSubmitted,
  onCancel,
}: ManualCircuitFormProps) {
  const submitLockRef = useRef(false)
  const [topology, setTopology] = useState('')
  const [variant, setVariant] = useState('')
  const [vccVolts, setVccVolts] = useState('')
  const [vccTolerancePct, setVccTolerancePct] = useState('')
  const [components, setComponents] = useState<ComponentSpec[]>([])
  const [connections, setConnections] = useState<CircuitConnection[]>([])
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
      setError('Enter the circuit type and the main chip name. If you are not sure, use the example circuit or leave this screen and retry with a photo.')
      return
    }
    if (components.length === 0) {
      setError('Add at least one part you can identify before continuing.')
      return
    }
    if (components.some((component) => !component.name.trim() || !component.kind.trim())) {
      setError('Enter a name and type for each part, or remove any blank part row.')
      return
    }
    if (connections.some((connection) => !connection.from_node.trim() || !connection.to_node.trim())) {
      setError('For each wire you add, enter both ends. Remove any blank wire row.')
      return
    }

    const parsedVcc = vccVolts.trim() ? Number(vccVolts.trim()) : null
    const parsedVccTol = vccTolerancePct.trim()
      ? Number(vccTolerancePct.trim())
      : null
    if (parsedVcc !== null && (!Number.isFinite(parsedVcc) || parsedVcc <= 0)) {
      setError('Power supply voltage must be a number greater than zero, or leave it blank if unknown.')
      return
    }
    if (parsedVccTol !== null && (!Number.isFinite(parsedVccTol) || parsedVccTol < 0 || parsedVccTol > 99)) {
      setError('Power supply tolerance must be between 0 and 99%.')
      return
    }
    if (components.some((component) =>
      (component.value !== null && !Number.isFinite(component.value)) ||
      (component.tolerance_pct != null &&
        (!Number.isFinite(component.tolerance_pct) ||
          component.tolerance_pct < 0 ||
          component.tolerance_pct > 100))
    )) {
      setError('Check that part values are numbers and tolerances are between 0 and 100%.')
      return
    }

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
        formatApiErrorMessage(err, 'Could not save your circuit details. Check your connection and try again.')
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
            Enter your circuit details
          </h3>
          <p className="text-xs text-text-muted">
            Enter only values and connections you can identify. Leave unknown values blank and mark uncertain details.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={submitting}
            onClick={handleLoadExample}
            className="px-2.5 py-1 text-xs border border-primary text-primary hover:bg-primary/10 rounded-sm font-semibold disabled:opacity-50"
          >
            Load NE555 example
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={onCancel}
            className="px-2.5 py-1 text-xs border border-border text-text-muted hover:text-text rounded-sm disabled:opacity-50"
          >
            Back
          </button>
        </div>
      </div>

      {templateLoaded && (
        <div
          role="status"
          className="border border-primary/50 bg-primary/10 px-3 py-2 rounded-sm text-xs text-text"
        >
          <strong className="text-primary">Example circuit loaded (editable):</strong>{' '}
          NE555 timer example (5 V, R1=10 kΩ, R2=47 kΩ, C1=10 µF, C2=10 nF, 12 connections). “Astable” means it repeats its on-and-off cycle.
          Review and edit any value or connection to match your actual circuit before submitting.
        </div>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <div>
          <label htmlFor="man-topology" className="block text-xs text-text-muted mb-1">
            Circuit type
          </label>
          <input
            id="man-topology"
            type="text"
            value={topology}
            disabled={submitting}
            onChange={(e) => setTopology(e.target.value)}
            placeholder="e.g. repeating timer"
            aria-describedby="man-topology-help"
            className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 text-sm text-text"
          />
          <p id="man-topology-help" className="mt-1 text-xs text-text-muted">Describe what it does. If you do not know, enter “Unknown”.</p>
        </div>
        <div>
          <label htmlFor="man-variant" className="block text-xs text-text-muted mb-1">
            Main chip or part
          </label>
          <input
            id="man-variant"
            type="text"
            value={variant}
            disabled={submitting}
            onChange={(e) => setVariant(e.target.value)}
            placeholder="e.g. NE555"
            aria-describedby="man-variant-help"
            className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text"
          />
          <p id="man-variant-help" className="mt-1 text-xs text-text-muted">Usually printed on the largest chip. If you cannot read it, enter “Unknown” rather than guessing.</p>
        </div>
        <div>
          <label htmlFor="man-vcc" className="block text-xs text-text-muted mb-1">
            Power supply voltage (V)
          </label>
          <input
            id="man-vcc"
            type="number"
            step="any"
            value={vccVolts}
            disabled={submitting}
            onChange={(e) => setVccVolts(e.target.value)}
            placeholder="e.g. 5"
            aria-describedby="man-vcc-help"
            className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text tabular-nums"
          />
          <p id="man-vcc-help" className="mt-1 text-xs text-text-muted">Read this from the power source label; do not guess.</p>
        </div>
        <div>
          <label htmlFor="man-vcc-tol" className="block text-xs text-text-muted mb-1">
            Power supply tolerance (how much it may vary, %)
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
          <div>
            <h4 className="text-sm font-semibold text-text">Parts in the circuit</h4>
            <p className="text-xs text-text-muted">Add each part you can identify. Copy its printed value and unit; leave unknown values blank.</p>
          </div>
          <button
            type="button"
            disabled={submitting}
            onClick={() =>
              setComponents((prev) => [
                ...prev,
                {
                  name: '',
                  kind: '',
                  value: null,
                  unit: null,
                  tolerance_pct: null,
                  confidence: 1.0,
                  tag: 'STUDENT_ENTERED',
                },
              ])
            }
            className="inline-flex items-center gap-1 px-2 py-1 text-xs border border-info text-info hover:bg-info/10 rounded-sm disabled:opacity-50"
          >
            <Plus className="w-3 h-3" aria-hidden="true" />
            Add part
          </button>
        </div>

        <div className="space-y-2">
          {components.map((c, idx) => (
            <div
              key={idx}
              className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-[1fr_1fr_90px_90px_100px_auto_auto] gap-2 items-end border border-border bg-surface p-2 rounded-sm"
            >
              <label className="block text-xs text-text-muted">Name (e.g. R1)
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
                placeholder="R1"
                className="min-w-0 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text"
              />
              </label>
              <label className="block text-xs text-text-muted">Part type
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
                placeholder="e.g. resistor"
                className="min-w-0 bg-surface-raised border border-border rounded-sm px-2 py-1 text-xs text-text"
              />
              </label>
              <label className="block text-xs text-text-muted">Value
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
              </label>
              <label className="block text-xs text-text-muted">Unit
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
                <option value="">Choose unit</option>
                {['Ohm', 'kOhm', 'MOhm', 'uF', 'nF', 'V', 'mA', 'Hz'].map((unit) => (
                  <option key={unit} value={unit}>
                    {formatMeasurementUnit(unit)}
                  </option>
                ))}
              </select>
              </label>
              <label className="block text-xs text-text-muted">Tolerance (how much value may vary, %)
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
                placeholder="e.g. 5"
                className="min-w-0 bg-surface-raised border border-border rounded-sm px-2 py-1 font-mono text-xs text-text tabular-nums"
              />
              </label>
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
          <div>
            <h4 className="text-sm font-semibold text-text">Connections you can confirm</h4>
            <p className="text-xs text-text-muted">Add a row only when you can identify both ends of a wire. For the NE555 example, “NE555.pin_1” means pin 1 on that chip.</p>
          </div>
          <button
            type="button"
            disabled={submitting}
            onClick={() =>
              setConnections((prev) => [
                ...prev,
                { from_node: '', to_node: '', tag: 'STUDENT_ENTERED', notes: '' },
              ])
            }
            className="inline-flex items-center gap-1 px-2 py-1 text-xs border border-info text-info hover:bg-info/10 rounded-sm disabled:opacity-50"
          >
            <Plus className="w-3 h-3" aria-hidden="true" />
            Add connection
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
                placeholder="From (e.g. NE555.pin_1)"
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
                placeholder="To (e.g. GND)"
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
          Details you are unsure about (optional)
        </label>
        <textarea
          id="man-missing"
          rows={2}
          value={missingNotes}
          disabled={submitting}
          onChange={(e) => setMissingNotes(e.target.value)}
          placeholder="For example: the marking on C1 is hard to read."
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
          Review these circuit details
          <ArrowRight className="w-4 h-4" aria-hidden="true" />
        </button>
      </div>
    </form>
  )
}
