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
    return `±${absStr}${unit && unit !== 'LOGIC' ? ` ${unit}` : ''}`
  }

  if (hasPct) {
    return formatTolerancePct(tolerancePct, emptyLabel)
  }

  if (hasAbs) {
    const absStr = Number(toleranceAbs.toPrecision(3))
    return `±${absStr}${unit && unit !== 'LOGIC' ? ` ${unit}` : ''}`
  }

  return emptyLabel
}
