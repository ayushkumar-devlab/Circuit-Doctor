import assert from 'node:assert/strict'
import test from 'node:test'
import {
  areUnitsCompatible,
  inferDefaultUnitForTest,
  validateCircuitImageFile,
} from './validation.ts'

test('validateCircuitImageFile accepts valid PNG, JPEG, WEBP', () => {
  assert.deepEqual(
    validateCircuitImageFile({ name: 'synthetic.png', type: 'image/png', size: 2048 }),
    { valid: true }
  )
  assert.deepEqual(
    validateCircuitImageFile({ name: 'photo.jpg', type: 'image/jpeg', size: 4096 }),
    { valid: true }
  )
  assert.deepEqual(
    validateCircuitImageFile({ name: 'photo.webp', type: 'image/webp', size: 1024 }),
    { valid: true }
  )
})

test('validateCircuitImageFile rejects unsupported formats, empty, and oversized files', () => {
  const badFmt = validateCircuitImageFile({
    name: 'bad.bmp',
    type: 'image/bmp',
    size: 1024,
  })
  assert.equal(badFmt.valid, false)
  assert.match(badFmt.error || '', /Unsupported image format/)

  const empty = validateCircuitImageFile({
    name: 'empty.png',
    type: 'image/png',
    size: 0,
  })
  assert.equal(empty.valid, false)

  const big = validateCircuitImageFile({
    name: 'huge.png',
    type: 'image/png',
    size: 11 * 1024 * 1024,
  })
  assert.equal(big.valid, false)
  assert.match(big.error || '', /10 MB/)
})

test('inferDefaultUnitForTest selects CONTINUITY/Ohm/mA/Hz appropriately without defaulting continuity to V', () => {
  assert.equal(inferDefaultUnitForTest(null), '')
  assert.equal(inferDefaultUnitForTest({ expected_unit: null, objective: 'Check the circuit', instrument: '' }), '')
  assert.equal(
    inferDefaultUnitForTest({
      expected_unit: null,
      objective: 'Verify continuity between U1 Pin 6 and C1 positive terminal',
      instrument: 'Multimeter in continuity/resistance mode',
    }),
    'CONTINUITY'
  )
  assert.equal(
    inferDefaultUnitForTest({
      expected_unit: 'CONTINUITY',
      objective: 'Check trace',
      instrument: 'Multimeter',
    }),
    'CONTINUITY'
  )
  assert.equal(
    inferDefaultUnitForTest({
      expected_unit: null,
      objective: 'Measure resistor RA resistance',
      instrument: 'Multimeter (Ohm)',
    }),
    'Ohm'
  )
  assert.equal(
    inferDefaultUnitForTest({
      expected_unit: null,
      objective: 'Measure supply current',
      instrument: 'Ammeter',
    }),
    'mA'
  )
  assert.equal(
    inferDefaultUnitForTest({
      expected_unit: null,
      objective: 'Measure Pin 3 output frequency',
      instrument: 'Oscilloscope',
    }),
    'Hz'
  )
})

test('areUnitsCompatible enforces unit family compatibility', () => {
  assert.equal(areUnitsCompatible('CONTINUITY', 'CONTINUITY'), true)
  assert.equal(areUnitsCompatible('CONTINUITY', 'V'), false)
  assert.equal(areUnitsCompatible('Ohm', 'kOhm'), true)
  assert.equal(areUnitsCompatible('Ohm', 'V'), false)
  assert.equal(areUnitsCompatible(null, 'V'), true)
})
