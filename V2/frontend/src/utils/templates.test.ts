import assert from 'node:assert/strict'
import test from 'node:test'
import { NE555_ASTABLE_EXAMPLE_TEMPLATE } from './templates.ts'

test('NE555_ASTABLE_EXAMPLE_TEMPLATE includes expected components, 5V supply, and 12 connections', () => {
  assert.equal(NE555_ASTABLE_EXAMPLE_TEMPLATE.topology, 'NE555 astable')
  assert.equal(NE555_ASTABLE_EXAMPLE_TEMPLATE.variant, 'NE555')
  assert.equal(NE555_ASTABLE_EXAMPLE_TEMPLATE.vcc_volts, 5)
  assert.equal(NE555_ASTABLE_EXAMPLE_TEMPLATE.components.length, 5)
  assert.equal(NE555_ASTABLE_EXAMPLE_TEMPLATE.connections.length, 12)

  const byName = Object.fromEntries(
    NE555_ASTABLE_EXAMPLE_TEMPLATE.components.map((c) => [c.name, c])
  )
  assert.equal(byName.RA.value, 10)
  assert.equal(byName.RA.unit, 'kOhm')
  assert.equal(byName.RB.value, 47)
  assert.equal(byName.RB.unit, 'kOhm')
  assert.equal(byName.C1.value, 10)
  assert.equal(byName.C1.unit, 'uF')
  assert.equal(byName.C2.value, 10)
  assert.equal(byName.C2.unit, 'nF')

  for (const conn of NE555_ASTABLE_EXAMPLE_TEMPLATE.connections) {
    assert.equal(conn.tag, 'STUDENT_ENTERED')
  }
})
