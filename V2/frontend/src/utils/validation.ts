import type { MeasurementUnit, TestStep } from '../types/api'

export const ALLOWED_IMAGE_MIME_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/webp',
])

export const MAX_IMAGE_BYTES = 10 * 1024 * 1024

export interface FileValidationResult {
  valid: boolean
  error?: string
}

export function validateCircuitImageFile(
  file: Pick<File, 'type' | 'size' | 'name'>,
  maxBytes: number = MAX_IMAGE_BYTES
): FileValidationResult {
  if (!ALLOWED_IMAGE_MIME_TYPES.has(file.type)) {
    return {
      valid: false,
      error:
        'Unsupported image format. Please upload a PNG, JPEG, or WEBP photograph.',
    }
  }
  if (file.size <= 0) {
    return {
      valid: false,
      error: 'Selected image file is empty.',
    }
  }
  if (file.size > maxBytes) {
    return {
      valid: false,
      error: `Image exceeds the ${(maxBytes / (1024 * 1024)).toFixed(0)} MB upload limit.`,
    }
  }
  return { valid: true }
}

export const ALL_MEASUREMENT_UNITS: MeasurementUnit[] = [
  'V',
  'mA',
  'Hz',
  'Ohm',
  'kOhm',
  'MOhm',
  'CONTINUITY',
  'HIGH',
  'LOW',
]

export function inferDefaultUnitForTest(
  test?: Pick<TestStep, 'expected_unit' | 'objective' | 'instrument'> | null
): MeasurementUnit | '' {
  if (
    test?.expected_unit &&
    ALL_MEASUREMENT_UNITS.includes(test.expected_unit as MeasurementUnit)
  ) {
    return test.expected_unit as MeasurementUnit
  }
  const text = `${test?.objective ?? ''} ${test?.instrument ?? ''}`.toLowerCase()
  if (text.includes('continuity')) return 'CONTINUITY'
  if (text.includes('resistance') || text.includes('ohm')) return 'Ohm'
  if (text.includes('current') || text.includes('ammeter')) return 'mA'
  if (
    text.includes('frequency') ||
    text.includes('oscilloscope') ||
    text.includes('hz')
  ) {
    return 'Hz'
  }
  return ''
}

export function areUnitsCompatible(
  expectedUnit: string | null | undefined,
  measuredUnit: MeasurementUnit
): boolean {
  if (!expectedUnit) return true
  const family = (u: string): string => {
    const low = u.trim().toLowerCase()
    if (low === 'high' || low === 'low') return 'LOGIC'
    if (low === 'continuity') return 'CONTINUITY'
    if (low === 'v' || low === 'mv') return 'V'
    if (low === 'ma' || low === 'a' || low === 'ua') return 'mA'
    if (low === 'hz' || low === 'khz' || low === 'mhz') return 'Hz'
    if (low === 'ohm' || low === 'kohm' || low === 'mohm') return 'Ohm'
    return u
  }
  return family(expectedUnit) === family(measuredUnit)
}
