export type FieldName =
  | 'experiment_label'
  | 'catalyst'
  | 'catalyst_charge'
  | 'metal_loading'
  | 'reactant'
  | 'product'
  | 'solvent'
  | 'reaction_time'
  | 'temperature'
  | 'pressure'
  | 'gas_composition'
  | 'flow_rate'
  | 'lhsv'
  | 'ghsv'
  | 'whsv'
  | 'yield'
  | 'conversion'
  | 'selectivity'
  | 'mass_activity'
  | 'ton'
  | 'tof'

export type TaskStatus =
  | 'queued'
  | 'parsing'
  | 'indexing'
  | 'extracting'
  | 'validating'
  | 'completed'
  | 'completed_with_review'
  | 'needs_clarification'
  | 'unsupported'
  | 'failed'

export type FieldStatus =
  'extracted' | 'not_found' | 'needs_review' | 'unsupported' | 'extraction_failed'

export type SourceType = 'text' | 'table' | 'table_like_text' | 'ocr_text'

export interface PaperResponse {
  paper_id: string
  file_name: string
  status: string
  page_count: number | null
  index_version: string | null
  warnings: string[]
  deduplicated: boolean
}

export interface TaskFilter {
  field_name: FieldName
  operator: 'equals' | 'contains' | 'range' | 'exists'
  value?: string | number | boolean | null
  min_value?: number | null
  max_value?: number | null
}

export interface CreateTaskRequest {
  paper_id: string
  instruction: string
  requested_fields: FieldName[]
  filters: TaskFilter[]
}

export interface TaskAcceptedResponse {
  task_id: string
  paper_id: string
  status: TaskStatus
  attempt_count: number
  queue_message_id: string
  deduplicated: boolean
}

export interface TaskStatusResponse {
  task_id: string
  paper_id: string
  status: TaskStatus
  attempt_count: number
  stage: string
  percent: number
  message: string | null
}

export interface TextValue {
  kind: 'text'
  raw_value: string
  normalized_value: string | null
}

export interface QuantityValue {
  kind: 'quantity'
  raw_value: string
  value: number | null
  unit: string | null
  normalized_value: number | null
  normalized_unit: string | null
}

export interface GasComponent {
  name: string
  value: number | null
  unit: string | null
  is_balance: boolean
}

export interface CompositionValue {
  kind: 'composition'
  raw_value: string
  components: GasComponent[]
  basis: string | null
}

export interface FlowValue {
  kind: 'flow'
  raw_value: string
  value: number | null
  unit: string | null
  phase: 'gas' | 'liquid' | 'mixed' | 'unknown'
  component: string | null
  at_standard_conditions: boolean | null
  standard_temperature_k: number | null
  standard_pressure_bar: number | null
}

export type FieldValue = TextValue | QuantityValue | CompositionValue | FlowValue

export interface BoundingBox {
  x0: number
  top: number
  x1: number
  bottom: number
}

export interface Evidence {
  evidence_id: string
  paper_id: string
  chunk_id: string
  page: number
  source_type: SourceType
  evidence_text: string
  confidence: number | null
  parser: string | null
  table_id: string | null
  row_start?: number | null
  row_end?: number | null
  bbox: BoundingBox | null
}

export interface ExtractedField {
  field_name: FieldName
  value: FieldValue | null
  status: FieldStatus
  evidence: Evidence[]
  confidence: number | null
  issues: string[]
  extractor: string | null
}

export interface ExperimentAnchor {
  anchor_id: string
  source_type: SourceType
  pages: number[]
  catalyst_evidence_id: string
  table_id: string | null
  row_start?: number | null
  row_end?: number | null
}

export interface ExperimentRecord {
  schema_version?: '1.0' | '2.0'
  experiment_id: string
  paper_id: string
  experiment_label: string | null
  anchor?: ExperimentAnchor | null
  fields: ExtractedField[]
  unlinked_fields?: ExtractedField[]
  record_evidence?: Evidence[]
  relationship_issues?: string[]
  linked_local_record_ids: string[]
  confidence: number | null
  needs_review: boolean
}

export interface TaskResultsResponse {
  task_id: string
  paper_id: string
  status: TaskStatus
  records: ExperimentRecord[]
}

export interface HealthResponse {
  status: string
  dependencies: Record<string, string>
}

export type ConversationIntent =
  | 'capabilities'
  | 'extraction'
  | 'evidence'
  | 'export'
  | 'status'
  | 'clarification'
  | 'confirmation'
  | 'cancellation'
  | 'resume'

export type ConversationStage =
  | 'idle'
  | 'awaiting_confirmation'
  | 'running'
  | 'retryable_failed'
  | 'completed'
  | 'needs_review'

export interface ExtractionRequestDraft {
  instruction: string
  requested_fields: FieldName[]
  filters: TaskFilter[]
  uses_default_fields: boolean
}

export interface ConversationTurn {
  message_id: string
  session_id: string
  role: 'user' | 'assistant'
  content: string
  intent: ConversationIntent | null
  skill: string | null
  created_at: string
}

export interface AgentMessageRequest {
  session_id: string
  message_id: string
  message: string
  paper_id?: string | null
  task_id?: string | null
}

export interface AgentMessageResponse {
  session_id: string
  message_id: string
  intent: ConversationIntent
  skill: string
  reply: string
  task: TaskAcceptedResponse | null
  stage: ConversationStage
  plan: ExtractionRequestDraft | null
  suggestions: string[]
}

export interface ConversationSessionResponse {
  session_id: string
  title: string
  stage: ConversationStage
  active_paper_id: string | null
  active_task_id: string | null
  plan: ExtractionRequestDraft | null
  messages: ConversationTurn[]
}

export interface ConversationSessionSummary {
  session_id: string
  title: string
  stage: ConversationStage
  active_paper_id: string | null
  active_task_id: string | null
  last_message: string
  updated_at: string
}

export interface ConversationSessionListResponse {
  sessions: ConversationSessionSummary[]
}

export interface ApiErrorDetail {
  code: string
  message: string
  request_id: string
  errors?: unknown[]
}
