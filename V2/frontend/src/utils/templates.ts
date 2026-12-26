import type { CircuitConnection, ComponentSpec } from '../types/api'
import type { CircuitModel } from '../types/api'

export interface CircuitTemplate {
  id: string
  label: string
  topology: string
  variant: string
  vcc_volts: number
  vcc_tolerance_pct: number | null
  components: ComponentSpec[]
  connections: CircuitConnection[]
}

export const NE555_ASTABLE_EXAMPLE_TEMPLATE: CircuitTemplate = {
  id: 'ne555_astable_5v_example',
  label: 'NE555 Astable Timer (5 V Example)',
  topology: 'NE555 astable',
  variant: 'NE555',
  vcc_volts: 5,
  vcc_tolerance_pct: 5,
  components: [
    {
      name: 'NE555',
      kind: 'IC',
      value: null,
      unit: null,
      tolerance_pct: null,
      confidence: 1.0,
      tag: 'STUDENT_ENTERED',
    },
    {
      name: 'R1',
      kind: 'resistor',
      value: 10,
      unit: 'kOhm',
      tolerance_pct: 5,
      confidence: 1.0,
      tag: 'STUDENT_ENTERED',
    },
    {
      name: 'R2',
      kind: 'resistor',
      value: 47,
      unit: 'kOhm',
      tolerance_pct: 5,
      confidence: 1.0,
      tag: 'STUDENT_ENTERED',
    },
    {
      name: 'C1',
      kind: 'capacitor',
      value: 10,
      unit: 'uF',
      tolerance_pct: 10,
      confidence: 1.0,
      tag: 'STUDENT_ENTERED',
    },
    {
      name: 'C2',
      kind: 'capacitor',
      value: 10,
      unit: 'nF',
      tolerance_pct: 10,
      confidence: 1.0,
      tag: 'STUDENT_ENTERED',
    },
  ],
  connections: [
    { from_node: 'NE555.pin_8', to_node: 'VCC', tag: 'STUDENT_ENTERED', notes: 'Supply voltage' },
    { from_node: 'NE555.pin_4', to_node: 'VCC', tag: 'STUDENT_ENTERED', notes: 'RESET tied to VCC' },
    { from_node: 'NE555.pin_1', to_node: 'GND', tag: 'STUDENT_ENTERED', notes: 'Ground' },
    { from_node: 'R1.terminal_1', to_node: 'VCC', tag: 'STUDENT_ENTERED', notes: 'R1 top to VCC' },
    { from_node: 'R1.terminal_2', to_node: 'NE555.pin_7', tag: 'STUDENT_ENTERED', notes: 'R1 bottom to DISCH' },
    { from_node: 'NE555.pin_2', to_node: 'NE555.pin_6', tag: 'STUDENT_ENTERED', notes: 'TRIG tied to THRES' },
    { from_node: 'R2.terminal_1', to_node: 'NE555.pin_7', tag: 'STUDENT_ENTERED', notes: 'R2 top to DISCH' },
    { from_node: 'R2.terminal_2', to_node: 'NE555.pin_6', tag: 'STUDENT_ENTERED', notes: 'R2 bottom to Pin 2/6 node' },
    { from_node: 'C1.pos', to_node: 'NE555.pin_6', tag: 'STUDENT_ENTERED', notes: 'C1+ to Pin 2/6 node' },
    { from_node: 'C1.neg', to_node: 'GND', tag: 'STUDENT_ENTERED', notes: 'C1- to GND' },
    { from_node: 'NE555.pin_5', to_node: 'C2.terminal_1', tag: 'STUDENT_ENTERED', notes: 'CONT to C2' },
    { from_node: 'C2.terminal_2', to_node: 'GND', tag: 'STUDENT_ENTERED', notes: 'C2 to GND' },
  ],
}

export function normalizeNE555ComponentNames(model: CircuitModel): CircuitModel {
  const normalizedComponents = model.components.map((component) => {
    const name = component.name.trim().toUpperCase()
    const normalizedName =
      name === 'RA'
        ? 'R1'
        : name === 'RB'
          ? 'R2'
          : name === 'U1'
            ? 'NE555'
            : component.name
    return { ...component, name: normalizedName }
  })

  const normalizeEndpoint = (endpoint: string) =>
    endpoint
      .replace(/^U1(?=\.)/i, 'NE555')
      .replace(/^RA(?=\.)/i, 'R1')
      .replace(/^RB(?=\.)/i, 'R2')

  return {
    ...model,
    components: normalizedComponents,
    connections: model.connections.map((connection) => ({
      ...connection,
      from_node: normalizeEndpoint(connection.from_node),
      to_node: normalizeEndpoint(connection.to_node),
    })),
  }
}
