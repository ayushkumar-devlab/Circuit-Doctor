import assert from 'node:assert/strict'
import test from 'node:test'
import { NE555_ASTABLE_EXAMPLE_TEMPLATE } from './templates.ts'
import { normalizeNE555ComponentNames } from './templates.ts'

test('NE555_ASTABLE_EXAMPLE_TEMPLATE includes expected components, 5V supply, and 12 connections', () => {
  assert.equal(NE555_ASTABLE_EXAMPLE_TEMPLATE.topology, 'NE555 astable')
  assert.equal(NE555_ASTABLE_EXAMPLE_TEMPLATE.variant, 'NE555')
  assert.ok(NE555_ASTABLE_EXAMPLE_TEMPLATE.components.some((c) => c.name === 'NE555'))
  assert.ok(NE555_ASTABLE_EXAMPLE_TEMPLATE.components.some((c) => c.name === 'R1'))
  assert.ok(NE555_ASTABLE_EXAMPLE_TEMPLATE.components.some((c) => c.name === 'R2'))
  assert.equal(NE555_ASTABLE_EXAMPLE_TEMPLATE.vcc_volts, 5)
  assert.equal(NE555_ASTABLE_EXAMPLE_TEMPLATE.components.length, 5)
  assert.equal(NE555_ASTABLE_EXAMPLE_TEMPLATE.connections.length, 12)

  const byName = Object.fromEntries(
    NE555_ASTABLE_EXAMPLE_TEMPLATE.components.map((c) => [c.name, c])
  )
  assert.equal(byName.R1.value, 10)
  assert.equal(byName.R1.unit, 'kOhm')
  assert.equal(byName.R2.value, 47)
  assert.equal(byName.R2.unit, 'kOhm')
  assert.equal(byName.C1.value, 10)
  assert.equal(byName.C1.unit, 'uF')
  assert.equal(byName.C2.value, 10)
  assert.equal(byName.C2.unit, 'nF')

  for (const conn of NE555_ASTABLE_EXAMPLE_TEMPLATE.connections) {
    assert.equal(conn.tag, 'STUDENT_ENTERED')
  }
})

test('normalizes legacy NE555 component names while preserving values', () => {
  const legacy = structuredClone(NE555_ASTABLE_EXAMPLE_TEMPLATE)
  legacy.components = legacy.components.map((component) =>
    component.name === 'NE555'
      ? { ...component, name: 'U1' }
      : component.name === 'R1'
        ? { ...component, name: 'RA' }
        : component.name === 'R2'
          ? { ...component, name: 'RB' }
          : component
  )
  legacy.connections = legacy.connections.map((connection) => ({
    ...connection,
    from_node: connection.from_node
      .replace(/^NE555(?=\.)/, 'U1')
      .replace(/^R1(?=\.)/, 'RA')
      .replace(/^R2(?=\.)/, 'RB'),
    to_node: connection.to_node
      .replace(/^NE555(?=\.)/, 'U1')
      .replace(/^R1(?=\.)/, 'RA')
      .replace(/^R2(?=\.)/, 'RB'),
  }))

  const normalized = normalizeNE555ComponentNames(legacy)
  const names = normalized.components.map((component) => component.name)
  assert.deepEqual(names.includes('R1'), true)
  assert.deepEqual(names.includes('R2'), true)
  assert.deepEqual(names.includes('NE555'), true)
  assert.equal(normalized.connections.some((connection) => connection.from_node.startsWith('U1.')), false)
})
