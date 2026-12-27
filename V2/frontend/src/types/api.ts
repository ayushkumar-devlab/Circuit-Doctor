export type SessionStatus =
  | 'Investigating'
  | 'Partially verified'
  | 'Resolved'
  | 'Unresolved'

export type WorkflowStep =
  | 'OBSERVE'
  | 'INVESTIGATE'
  | 'TEST'
  | 'ANALYSE'
  | 'ADAPT'
  | 'VERIFY'

export type ClaimTag = 'OBSERVED' | 'STUDENT_ENTERED' | 'ASSUMED'

export type DiagnosticMode = 'ai' | 'manual_only'

export type CircuitSource = 'ai_perceived' | 'student_manual' | 'demo_example'

export type HypothesisStatus = 'open' | 'supported' | 'weakened' | 'eliminated'

export type MeasurementUnit =
  | 'V'
  | 'mA'
  | 'Hz'
  | 'Ohm'
  | 'kOhm'
  | 'MOhm'
  | 'CONTINUITY'
  | 'HIGH'
  | 'LOW'

export type VerdictType = 'MATCH' | 'MISMATCH' | 'INCONCLUSIVE'

export interface ComponentSpec {
  name: string
  kind: string
  value?: number | null
  unit?: string | null
  tolerance_pct?: number | null
  confidence: number
  tag: ClaimTag
}

export interface CircuitConnection {
  from_node: string
  to_node: string
  tag: ClaimTag
  notes?: string | null
}

export interface CircuitModel {
  topology: string
  variant: string
  vcc_volts?: number | null
  vcc_tolerance_pct?: number | null
  components: ComponentSpec[]
  connections: CircuitConnection[]
  missing_info: string[]
  confirmed_by_student: boolean
}

export interface Hypothesis {
  id: string
  title: string
  evidence_summary: string
  tag: ClaimTag
  status: HypothesisStatus
  rationale: string
}

export interface TestStep {
  test_id: string
  objective: string
  instrument: string
  test_point: string
  procedure: string[]
  expected_result_text: string
  expected_numeric?: number | null
  expected_unit?: string | null
  expected_min?: number | null
  expected_max?: number | null
  tolerance_pct?: number | null
  tolerance_justification?: string | null
  safety: string
  investigates_hypothesis_ids: string[]
  repeat_reason?: string | null
  completed: boolean
}

export interface MeasurementInput {
  test_id: string
  target_quantity: string
  value?: number | string | null
  unit: MeasurementUnit
  instrument?: string | null
  instrument_accuracy_pct?: number | null
  instrument_full_scale?: number | null
  instrument_resolution?: number | null
  notes: string
}

export interface ComparisonVerdict {
  verdict_id: string
  verdict: VerdictType
  expected_value?: number | string | null
  expected_unit?: string | null
  measured_value?: number | string | null
  measured_unit?: string | null
  tolerance_abs?: number | null
  tolerance_pct?: number | null
  tolerance_justification?: string | null
  within_tolerance: boolean
  reasoning: string
}

export interface ObservationRecord {
  measurement: MeasurementInput
  verdict: ComparisonVerdict
  recorded_at: string
}

export interface DiagnosticLogEntry {
  timestamp: string
  step: WorkflowStep
  message: string
  tag: ClaimTag
}

export interface HealthResponse {
  status: string
  service: string
  session_store: string
}

export interface ApiErrorPayload {
  error: string
  detail: string
  session_id?: string | null
}

export interface CreateSessionResponse {
  session_id: string
  status: SessionStatus
  workflow_step: WorkflowStep
  circuit_model: CircuitModel
  missing_information: string[]
  confirmation_required: boolean
}

export interface ConfirmSessionRequest {
  circuit_model: CircuitModel
  manual_only?: boolean
}

export interface ManualCircuitRequest {
  circuit_model: CircuitModel
}

export interface ConfirmSessionResponse {
  session_id: string
  status: SessionStatus
  workflow_step: WorkflowStep
  circuit_model: CircuitModel
  hypotheses: Hypothesis[]
  first_test: TestStep
}

export interface ObservationRequest {
  test_id: string
  measured_value: number | string | null
  unit: MeasurementUnit
  notes: string
  instrument?: string | null
  instrument_accuracy_pct?: number | null
  instrument_resolution?: number | null
  instrument_full_scale?: number | null
}

export interface ObservationResponse {
  session_id: string
  status: SessionStatus
  workflow_step: WorkflowStep
  observation: ObservationRecord
  verdict: ComparisonVerdict
  hypotheses: Hypothesis[]
  next_test?: TestStep | null
  ai_followup_error?: string | null
}

export interface SoftwareAnalysisResult {
  supported: boolean
  circuit_family: string
  source_label: 'CALCULATED' | string
  frequency_hz?: number | null
  period_s?: number | null
  t_high_s?: number | null
  t_low_s?: number | null
  output_waveform_duty_cycle?: number | null
  output_driver_duty_cycle?: number | null
  frequency_min_hz?: number | null
  frequency_max_hz?: number | null
  tolerance_justification?: string | null
  datasheet_reference?: string | null
  notes: string
}

export interface SessionDetailResponse {
  session_id: string
  problem_description: string
  status: SessionStatus
  workflow_step: WorkflowStep
  detected_circuit: CircuitModel
  confirmed_circuit?: CircuitModel | null
  hypotheses: Hypothesis[]
  tests: TestStep[]
  observations: ObservationRecord[]
  evidence_log: DiagnosticLogEntry[]
  missing_information: string[]
  diagnostic_mode?: DiagnosticMode
  circuit_source?: CircuitSource
  software_analysis?: SoftwareAnalysisResult | null
  created_at: string
  updated_at: string
}

export interface ReportMeasurementEntry {
  test_id: string
  target_quantity: string
  expected_value?: number | string | null
  expected_unit?: string | null
  measured_value?: number | string | null
  measured_unit?: string | null
  tolerance_abs?: number | null
  tolerance_pct?: number | null
  tolerance_justification?: string | null
  verdict: VerdictType | string
  reasoning: string
  recorded_at: string
}

export interface SessionReportResponse {
  session_id: string
  created_at: string
  updated_at: string
  problem_description: string
  confirmed_circuit?: CircuitModel | null
  components: ComponentSpec[]
  connections: CircuitConnection[]
  hypothesis_history: Hypothesis[]
  tests_performed: TestStep[]
  measurements: ReportMeasurementEntry[]
  unresolved_issues: string[]
  missing_information: string[]
  final_status: SessionStatus
  verified: boolean
  resolved_by_verdict_id?: string | null
  diagnostic_mode?: DiagnosticMode
  circuit_source?: CircuitSource
  software_analysis?: SoftwareAnalysisResult | null
}

export interface RecentSessionSummary {
  session_id: string
  problem_description: string
  topology: string
  status: SessionStatus
  updated_at: string
}

export type KnowledgeSourceType = 'pdf' | 'structured_reference'

export interface AgentCitation {
  source_type: KnowledgeSourceType
  doc_id: string
  title: string
  manufacturer?: string | null
  document_number?: string | null
  revision?: string | null
  page_number?: number | null
  section?: string | null
  label: string
}

export interface AgentToolCallRecord {
  tool_name: string
  arguments: Record<string, unknown>
  succeeded: boolean
  error?: string | null
}

export interface AgentAskRequest {
  question: string
}

export interface AgentAskResponse {
  session_id: string
  answer: string
  citations: AgentCitation[]
  tool_calls: AgentToolCallRecord[]
  round_trips: number
  needs_clarification: boolean
  fallback_used: boolean
  unavailable_reason?: string | null
}
