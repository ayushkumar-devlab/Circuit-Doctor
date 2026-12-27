import assert from 'node:assert/strict'
import test from 'node:test'
import {
  formatComponentName,
  formatMeasurementTolerance,
  formatMeasurementUnit,
  formatStudentText,
  formatTolerancePct,
  isNe555Circuit,
} from './formatters.ts'

test('formats NE555 component names and units when circuit is NE555', () => {
  const ne555Ctx = { isNe555: true }
  assert.equal(formatComponentName('RA', 'resistor', ne555Ctx), 'R1')
  assert.equal(formatComponentName('RB', 'resistor', ne555Ctx), 'R2')
  assert.equal(formatComponentName('C', 'capacitor', ne555Ctx), 'C1')
  assert.equal(formatComponentName('C', 'resistor', ne555Ctx), 'C')
  assert.equal(formatComponentName('U1', 'IC', ne555Ctx), 'NE555')
  assert.equal(formatMeasurementUnit('Ohm'), 'Ω')
  assert.equal(formatMeasurementUnit('kOhm'), 'kΩ')
  assert.equal(formatMeasurementUnit('MOhm'), 'MΩ')
  assert.equal(formatMeasurementUnit('uF'), 'µF')
  assert.equal(formatMeasurementUnit('nF'), 'nF')
})

test('preserves original component names in generic circuits such as LM358 with U1 and capacitor C', () => {
  const genericModel = {
    topology: 'Op-amp inverting amplifier',
    variant: 'LM358',
    components: [
      { name: 'U1', kind: 'IC' },
      { name: 'RA', kind: 'resistor' },
      { name: 'RB', kind: 'resistor' },
      { name: 'C', kind: 'capacitor' },
    ],
  }
  const genericCtx = { isNe555: isNe555Circuit(genericModel) }
  assert.equal(genericCtx.isNe555, false)
  assert.equal(formatComponentName('U1', 'IC', genericCtx), 'U1')
  assert.equal(formatComponentName('RA', 'resistor', genericCtx), 'RA')
  assert.equal(formatComponentName('RB', 'resistor', genericCtx), 'RB')
  assert.equal(formatComponentName('C', 'capacitor', genericCtx), 'C')
  assert.equal(formatComponentName('U1', 'IC'), 'U1')

  assert.equal(
    formatStudentText('Measure RA (10 kOhm) and C (10 uF) on U1', genericCtx),
    'Measure RA (10 kΩ) and C (10 µF) on U1'
  )
  assert.equal(
    formatStudentText('Check 100 Ohm, 1 MOhm, and 10 nF', genericCtx),
    'Check 100 Ω, 1 MΩ, and 10 nF'
  )
})

test('isNe555Circuit detects NE555 by variant, topology, or IC component', () => {
  assert.equal(isNe555Circuit({ topology: 'astable', variant: 'NE555' }), true)
  assert.equal(isNe555Circuit({ topology: 'NE555 astable', variant: '' }), true)
  assert.equal(
    isNe555Circuit({
      topology: 'Timer circuit',
      variant: '',
      components: [{ name: 'NE555P', kind: 'IC' }],
    }),
    true
  )
  assert.equal(
    isNe555Circuit({
      topology: 'Voltage regulator',
      variant: 'LM7805',
      components: [{ name: 'U1', kind: 'IC' }],
    }),
    false
  )
})

test('formats saved legacy names and units in NE555 student-facing text', () => {
  const ne555Ctx = { isNe555: true }
  assert.equal(
    formatStudentText('Measure RA resistance at U1 Pin 6; C1 is 10 uF', ne555Ctx),
    'Measure R1 resistance at NE555 Pin 6; C1 is 10 µF'
  )
  assert.equal(formatStudentText('RB and RA', ne555Ctx), 'R2 and R1')
  assert.equal(formatStudentText('C1 is 10 uF; C2 is 10 nF', ne555Ctx), 'C1 is 10 µF; C2 is 10 nF')
})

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
