import assert from 'node:assert/strict'
import test from 'node:test'
import { formatMeasurementTolerance, formatTolerancePct } from './formatters.ts'

test('formatTolerancePct rounds to max 2 decimal places', () => {
  assert.equal(formatTolerancePct(3.22222222222222126), '±3.22%')
  assert.equal(formatTolerancePct(5.0), '±5%')
  assert.equal(formatTolerancePct(2.5), '±2.5%')
  assert.equal(formatTolerancePct(1.996), '±2%')
  assert.equal(formatTolerancePct(0), '±0%')
})

test('formatTolerancePct handles null, undefined, and non-finite values', () => {
  assert.equal(formatTolerancePct(null), 'None')
  assert.equal(formatTolerancePct(undefined, 'Not established'), 'Not established')
  assert.equal(formatTolerancePct(Number.NaN, 'Unknown'), 'Unknown')
})

test('formatMeasurementTolerance formats pct, abs, and empty cases', () => {
  assert.equal(
    formatMeasurementTolerance({ tolerancePct: 3.222222222, toleranceAbs: 0.29, unit: 'V' }),
    '±3.22%'
  )
  assert.equal(
    formatMeasurementTolerance({ tolerancePct: 3.222222222, toleranceAbs: 0.29, unit: 'V', preferAbs: true }),
    '±0.29 V'
  )
  assert.equal(
    formatMeasurementTolerance({ tolerancePct: null, toleranceAbs: 0.05, unit: 'V' }),
    '±0.05 V'
  )
  assert.equal(
    formatMeasurementTolerance({ tolerancePct: null, toleranceAbs: null, emptyLabel: 'None' }),
    'None'
  )
})
