import type { CircuitConnection, ComponentSpec } from '../types/api'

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
      name: 'U1',
      kind: 'IC',
      value: null,
      unit: null,
      tolerance_pct: null,
      confidence: 1.0,
      tag: 'STUDENT_ENTERED',
    },
    {
      name: 'RA',
      kind: 'resistor',
      value: 10,
      unit: 'kOhm',
      tolerance_pct: 5,
      confidence: 1.0,
      tag: 'STUDENT_ENTERED',
    },
    {
      name: 'RB',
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
    { from_node: 'U1.pin_8', to_node: 'VCC', tag: 'STUDENT_ENTERED', notes: 'Supply VCC' },
    { from_node: 'U1.pin_4', to_node: 'VCC', tag: 'STUDENT_ENTERED', notes: 'RESET tied to VCC' },
    { from_node: 'U1.pin_1', to_node: 'GND', tag: 'STUDENT_ENTERED', notes: 'Ground' },
    { from_node: 'RA.terminal_1', to_node: 'VCC', tag: 'STUDENT_ENTERED', notes: 'RA top to VCC' },
    { from_node: 'RA.terminal_2', to_node: 'U1.pin_7', tag: 'STUDENT_ENTERED', notes: 'RA bottom to DISCH' },
    { from_node: 'U1.pin_2', to_node: 'U1.pin_6', tag: 'STUDENT_ENTERED', notes: 'TRIG tied to THRES' },
    { from_node: 'RB.terminal_1', to_node: 'U1.pin_7', tag: 'STUDENT_ENTERED', notes: 'RB top to DISCH' },
    { from_node: 'RB.terminal_2', to_node: 'U1.pin_6', tag: 'STUDENT_ENTERED', notes: 'RB bottom to Pin 2/6 node' },
    { from_node: 'C1.pos', to_node: 'U1.pin_6', tag: 'STUDENT_ENTERED', notes: 'C1+ to Pin 2/6 node' },
    { from_node: 'C1.neg', to_node: 'GND', tag: 'STUDENT_ENTERED', notes: 'C1- to GND' },
    { from_node: 'U1.pin_5', to_node: 'C2.terminal_1', tag: 'STUDENT_ENTERED', notes: 'CONT to C2' },
    { from_node: 'C2.terminal_2', to_node: 'GND', tag: 'STUDENT_ENTERED', notes: 'C2 to GND' },
  ],
}
