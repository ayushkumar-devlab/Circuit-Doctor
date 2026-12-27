/**
 * Format a tolerance percentage rounded to at most 2 decimal places
 * without altering underlying backend numeric values.
 */
export function formatTolerancePct(
  pct: number | null | undefined,
  emptyLabel = 'None'
): string {
  if (pct === null || pct === undefined || !Number.isFinite(pct)) {
    return emptyLabel
  }
  const rounded = Number(pct.toFixed(2))
  return `±${rounded}%`
}

export function formatMeasurementUnit(unit: string | null | undefined): string {
  if (!unit) return ''
  const units: Record<string, string> = {
    kOhm: 'kΩ',
    MOhm: 'MΩ',
    Ohm: 'Ω',
    uF: 'µF',
    nF: 'nF',
    mA: 'mA',
    V: 'V',
    Hz: 'Hz',
    ms: 'ms',
  }
  return units[unit] || unit
}

export interface CircuitFormatContext {
  isNe555?: boolean
}

export function isNe555Circuit(
  circuit?: {
    topology?: string | null
    variant?: string | null
    components?: Array<{ name?: string | null; kind?: string | null }> | null
  } | null
): boolean {
  if (!circuit) return false
  const summary = `${circuit.variant || ''} ${circuit.topology || ''}`
  if (/\b(?:ne|lm|sa|se|tlc)?555[a-z]*\b/i.test(summary)) {
    return true
  }
  return Boolean(
    circuit.components?.some(
      (c) =>
        c.kind?.toLowerCase() === 'ic' &&
        /\b(?:ne|lm|sa|se|tlc)?555[a-z]*\b/i.test(c.name || '')
    )
  )
}

export function formatComponentName(
  name: string,
  kind?: string | null,
  context?: CircuitFormatContext
): string {
  if (context?.isNe555 !== true) {
    return name
  }
  const upper = name.trim().toUpperCase()
  if (upper === 'RA') return 'R1'
  if (upper === 'RB') return 'R2'
  if (upper === 'C' && kind?.toLowerCase() === 'capacitor') return 'C1'
  if (upper === 'U1' || upper === 'NE555_TIMER_IC') return 'NE555'
  if (upper.includes('555') && kind?.toLowerCase() === 'ic') return 'NE555'
  return name
}

export function formatStudentText(
  text: string | null | undefined,
  context?: CircuitFormatContext
): string {
  if (!text) return ''
  let formatted = text
  if (context?.isNe555 === true) {
    formatted = formatted
      .replace(/\bNE555_TIMER_IC\b/g, 'NE555')
      .replace(/\bU1\b/g, 'NE555')
      .replace(/\bRA\b/g, 'R1')
      .replace(/\bRB\b/g, 'R2')
  }
  return formatted
    .replace(/\bkOhm\b/g, 'kΩ')
    .replace(/\bMOhm\b/g, 'MΩ')
    .replace(/\bOhm\b/g, 'Ω')
    .replace(/\buF\b/g, 'µF')
    .replace(/\bnF\b/g, 'nF')
    .replace(/([0-9])\s+([kKmM]?Ohm)\b/g, (_match, value, unit) =>
      `${value} ${formatMeasurementUnit(unit)}`
    )
}

/**
 * Format measurement tolerance consistently across VerdictBanner and ReportPage.
 * Prefers tolerance percentage (rounded to max 2 decimals) when present,
 * falling back to absolute tolerance or an explicit empty label.
 */
export function formatMeasurementTolerance(params: {
  tolerancePct?: number | null
  toleranceAbs?: number | null
  unit?: string | null
  preferAbs?: boolean
  emptyLabel?: string
}): string {
  const {
    tolerancePct,
    toleranceAbs,
    unit,
    preferAbs = false,
    emptyLabel = 'Not established',
  } = params

  const hasPct =
    tolerancePct !== null &&
    tolerancePct !== undefined &&
    Number.isFinite(tolerancePct)
  const hasAbs =
    toleranceAbs !== null &&
    toleranceAbs !== undefined &&
    Number.isFinite(toleranceAbs)

  if (preferAbs && hasAbs) {
    const absStr = Number(toleranceAbs.toPrecision(3))
    const displayUnit = formatMeasurementUnit(unit)
    return `±${absStr}${displayUnit && displayUnit !== 'LOGIC' ? ` ${displayUnit}` : ''}`
  }

  if (hasPct) {
    return formatTolerancePct(tolerancePct, emptyLabel)
  }

  if (hasAbs) {
    const absStr = Number(toleranceAbs.toPrecision(3))
    const displayUnit = formatMeasurementUnit(unit)
    return `±${absStr}${displayUnit && displayUnit !== 'LOGIC' ? ` ${displayUnit}` : ''}`
  }

  return emptyLabel
}
