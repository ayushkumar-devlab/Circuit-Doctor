import { useEffect, useState, type FormEvent } from 'react'
import { Send } from 'lucide-react'
import type {
  MeasurementUnit,
  ObservationRequest,
  TestStep,
} from '../types/api'
import {
  ALL_MEASUREMENT_UNITS,
  areUnitsCompatible,
  inferDefaultUnitForTest,
} from '../utils/validation'

interface MeasurementFormProps {
  activeTests: TestStep[]
  disabled?: boolean
  submitting?: boolean
  error?: string | null
  onSubmit: (payload: ObservationRequest) => Promise<void> | void
}

const UNIT_LABELS: Record<MeasurementUnit, string> = {
  V: 'V — Voltage',
  mA: 'mA — Current',
  Hz: 'Hz — Frequency',
  Ohm: 'Ω — Resistance',
  kOhm: 'kΩ — Resistance',
  MOhm: 'MΩ — Resistance',
  CONTINUITY: 'Continuity — connected or open',
  HIGH: 'High — logic level',
  LOW: 'Low — logic level',
}

export function MeasurementForm({
  activeTests,
  disabled = false,
  submitting = false,
  error = null,
  onSubmit,
}: MeasurementFormProps) {
  const [selectedTestId, setSelectedTestId] = useState<string>(
    activeTests[0]?.test_id || ''
  )
  const [measuredValue, setMeasuredValue] = useState<string>('')
  const [continuityState, setContinuityState] = useState<'CONTINUITY' | 'OPEN'>(
    'CONTINUITY'
  )
  const [unit, setUnit] = useState<MeasurementUnit>(() =>
    inferDefaultUnitForTest(activeTests[0])
  )
  const [instrument, setInstrument] = useState<string>(
    activeTests[0]?.instrument || ''
  )
  const [accuracyPct, setAccuracyPct] = useState<string>('')
  const [resolution, setResolution] = useState<string>('')
  const [fullScale, setFullScale] = useState<string>('')
  const [notes, setNotes] = useState<string>('')
  const [validationError, setValidationError] = useState<string | null>(null)

  const firstActiveId = activeTests[0]?.test_id || ''
  useEffect(() => {
    const first = activeTests[0]
    if (!first) return
    setSelectedTestId(first.test_id)
    setUnit(inferDefaultUnitForTest(first))
    setContinuityState('CONTINUITY')
    setInstrument(first.instrument || '')
    setMeasuredValue('')
    setNotes('')
    setValidationError(null)
  }, [firstActiveId])

  const effectiveTestId =
    activeTests.some((t) => t.test_id === selectedTestId)
      ? selectedTestId
      : activeTests[0]?.test_id || ''

  const activeTest =
    activeTests.find((t) => t.test_id === effectiveTestId) || activeTests[0]

  const isLogicUnit = unit === 'HIGH' || unit === 'LOW'
  const isContinuityUnit = unit === 'CONTINUITY'
  const isResistanceUnit = unit === 'Ohm' || unit === 'kOhm' || unit === 'MOhm'

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    setValidationError(null)

    if (!effectiveTestId) {
      setValidationError('There is no current test waiting for a measurement.')
      return
    }

    if (!areUnitsCompatible(activeTest?.expected_unit, unit)) {
      setValidationError(
        `The selected unit (${unit}) does not match the unit needed for this test (${activeTest?.expected_unit}).`
      )
      return
    }

    let parsedValue: number | string | null = null
    if (isLogicUnit) {
      parsedValue = unit
    } else if (isContinuityUnit) {
      parsedValue = continuityState
    } else {
      const trimmed = measuredValue.trim()
      if (!trimmed) {
        setValidationError('Measured value is required for numeric units.')
        return
      }
      const num = Number(trimmed)
      if (!Number.isFinite(num)) {
        setValidationError('Measured value must be a finite number.')
        return
      }
      if ((unit === 'Hz' || isResistanceUnit) && num < 0) {
        setValidationError(
          unit === 'Hz'
            ? 'Frequency cannot be negative.'
            : 'Resistance cannot be negative.'
        )
        return
      }
      parsedValue = num
    }

    let parsedAcc: number | null = null
    if (accuracyPct.trim()) {
      const n = Number(accuracyPct.trim())
      if (!Number.isFinite(n) || n < 0 || n > 50) {
        setValidationError('Instrument accuracy % must be between 0 and 50.')
        return
      }
      parsedAcc = n
    }

    let parsedRes: number | null = null
    if (resolution.trim()) {
      const n = Number(resolution.trim())
      if (!Number.isFinite(n) || n < 0) {
        setValidationError('Instrument resolution must be >= 0.')
        return
      }
      parsedRes = n
    }

    let parsedFs: number | null = null
    if (fullScale.trim()) {
      const n = Number(fullScale.trim())
      if (!Number.isFinite(n) || n <= 0) {
        setValidationError('Instrument full scale must be > 0.')
        return
      }
      parsedFs = n
    }

    await onSubmit({
      test_id: effectiveTestId,
      measured_value: parsedValue,
      unit,
      notes: notes.trim(),
      instrument: instrument.trim() || null,
      instrument_accuracy_pct: parsedAcc,
      instrument_resolution: parsedRes,
      instrument_full_scale: parsedFs,
    })
  }

  if (activeTests.length === 0) {
    return (
      <div className="border border-border bg-surface-raised/40 p-4 rounded-sm text-sm text-text-muted">
        No pending tests are awaiting measurement.
      </div>
    )
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4" noValidate>
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <div>
          <label
            htmlFor="obs-test-id"
            className="block text-xs text-text-muted mb-1"
          >
            Test ID
          </label>
          <select
            id="obs-test-id"
            value={effectiveTestId}
            disabled={disabled || submitting}
            onChange={(e) => setSelectedTestId(e.target.value)}
            className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text"
          >
            {activeTests.map((t) => (
              <option key={t.test_id} value={t.test_id}>
                {t.test_id} — {t.test_point}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label
            htmlFor="obs-measured-value"
            className="block text-xs text-text-muted mb-1"
          >
            {isContinuityUnit ? 'Continuity Result' : 'Measured Value'}
          </label>
          {isContinuityUnit ? (
            <select
              id="obs-measured-value"
              value={continuityState}
              disabled={disabled || submitting}
              onChange={(e) =>
                setContinuityState(e.target.value as 'CONTINUITY' | 'OPEN')
              }
              className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text"
            >
              <option value="CONTINUITY">CONTINUITY (Connected / Beep)</option>
              <option value="OPEN">OPEN (No Continuity / OL)</option>
            </select>
          ) : (
            <input
              id="obs-measured-value"
              type={isLogicUnit ? 'text' : 'number'}
              step="any"
              value={isLogicUnit ? unit : measuredValue}
              disabled={disabled || submitting || isLogicUnit}
              onChange={(e) => setMeasuredValue(e.target.value)}
              placeholder={
                isLogicUnit
                  ? unit
                  : isResistanceUnit
                    ? 'e.g. 10.0'
                    : 'e.g. 4.98'
              }
              className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text tabular-nums disabled:opacity-60"
            />
          )}
        </div>

        <div>
          <label
            htmlFor="obs-unit"
            className="block text-xs text-text-muted mb-1"
          >
            Unit
          </label>
          <select
            id="obs-unit"
            value={unit}
            disabled={disabled || submitting}
            onChange={(e) => setUnit(e.target.value as MeasurementUnit)}
            className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-sm text-text"
          >
            {ALL_MEASUREMENT_UNITS.map((u) => (
              <option key={u} value={u}>
                {UNIT_LABELS[u]}
              </option>
            ))}
          </select>
        </div>
      </div>

      {(isContinuityUnit || isResistanceUnit) && (
        <div className="border border-warning/40 bg-warning/10 text-warning px-3 py-2 rounded-sm text-xs">
          Power OFF the circuit and discharge capacitors before measuring continuity or resistance.
        </div>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
        <div>
          <label
            htmlFor="obs-instrument"
            className="block text-xs text-text-muted mb-1"
          >
            Instrument
          </label>
          <input
            id="obs-instrument"
            type="text"
            value={instrument}
            disabled={disabled || submitting}
            onChange={(e) => setInstrument(e.target.value)}
            placeholder="Multimeter"
            className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-xs text-text"
          />
        </div>
        <div>
          <label
            htmlFor="obs-acc"
            className="block text-xs text-text-muted mb-1"
          >
            Accuracy (±%)
          </label>
          <input
            id="obs-acc"
            type="number"
            step="any"
            min="0"
            max="50"
            value={accuracyPct}
            disabled={disabled || submitting}
            onChange={(e) => setAccuracyPct(e.target.value)}
            placeholder="Optional"
            className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-xs text-text tabular-nums"
          />
        </div>
        <div>
          <label
            htmlFor="obs-res"
            className="block text-xs text-text-muted mb-1"
          >
            Resolution
          </label>
          <input
            id="obs-res"
            type="number"
            step="any"
            min="0"
            value={resolution}
            disabled={disabled || submitting}
            onChange={(e) => setResolution(e.target.value)}
            placeholder="Optional"
            className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-xs text-text tabular-nums"
          />
        </div>
        <div>
          <label
            htmlFor="obs-fs"
            className="block text-xs text-text-muted mb-1"
          >
            Full Scale
          </label>
          <input
            id="obs-fs"
            type="number"
            step="any"
            min="0"
            value={fullScale}
            disabled={disabled || submitting}
            onChange={(e) => setFullScale(e.target.value)}
            placeholder="Optional"
            className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 font-mono text-xs text-text tabular-nums"
          />
        </div>
      </div>

      <div>
        <label
          htmlFor="obs-notes"
          className="block text-xs text-text-muted mb-1"
        >
          Observation Notes
        </label>
        <textarea
          id="obs-notes"
          rows={2}
          maxLength={1000}
          value={notes}
          disabled={disabled || submitting}
          onChange={(e) => setNotes(e.target.value)}
          placeholder="Probe placement, LED behaviour, or stability notes..."
          className="w-full bg-surface-raised border border-border rounded-sm px-2.5 py-1.5 text-sm text-text"
        />
      </div>

      {(validationError || error) && (
        <div
          role="alert"
          className="border border-danger bg-danger/10 text-danger px-3 py-2 rounded-sm text-xs font-mono"
        >
          {validationError || error}
        </div>
      )}

      <div className="flex justify-end">
        <button
          type="submit"
          disabled={disabled || submitting}
          className="chamfer inline-flex items-center gap-2 px-4 py-2 bg-primary text-bg font-semibold text-sm hover:opacity-90 disabled:opacity-50"
        >
          <Send className="w-4 h-4" aria-hidden="true" />
          {submitting ? 'Submitting measurement...' : 'Submit Measurement'}
        </button>
      </div>
    </form>
  )
}
