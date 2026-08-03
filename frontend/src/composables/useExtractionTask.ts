import { computed, onUnmounted, ref } from 'vue'

import { DEFAULT_FIELDS } from '@/constants/fields'
import { ApiRequestError, apiClient, type ChemExtractClient } from '@/services/api'
import type {
  FieldName,
  PaperResponse,
  TaskAcceptedResponse,
  TaskResultsResponse,
  TaskStatus,
  TaskStatusResponse,
} from '@/types/api'

const MAX_PDF_BYTES = 50 * 1024 * 1024
const TERMINAL_STATUSES = new Set<TaskStatus>([
  'completed',
  'completed_with_review',
  'needs_clarification',
  'unsupported',
  'failed',
])

export type WorkflowPhase = 'idle' | 'submitting' | 'running' | 'done' | 'error'

export function useExtractionTask(client: ChemExtractClient = apiClient, pollIntervalMs = 1500) {
  const file = ref<File | null>(null)
  const instruction = ref('抽取文献中的催化反应条件、性能指标，并为每个字段返回页码和原文证据。')
  const selectedFields = ref<FieldName[]>([...DEFAULT_FIELDS])
  const paper = ref<PaperResponse | null>(null)
  const task = ref<TaskAcceptedResponse | null>(null)
  const progress = ref<TaskStatusResponse | null>(null)
  const results = ref<TaskResultsResponse | null>(null)
  const phase = ref<WorkflowPhase>('idle')
  const error = ref<string | null>(null)
  const requestId = ref<string | null>(null)
  let pollTimer: ReturnType<typeof setTimeout> | null = null
  let idempotencyKey: string | null = null

  const canSubmit = computed(
    () =>
      file.value !== null &&
      instruction.value.trim().length >= 3 &&
      selectedFields.value.length > 0 &&
      phase.value !== 'submitting' &&
      phase.value !== 'running',
  )

  function setFile(nextFile: File | null): void {
    if (!nextFile) {
      file.value = null
      return
    }
    if (nextFile.type !== 'application/pdf' && !nextFile.name.toLowerCase().endsWith('.pdf')) {
      setError('请选择 PDF 文件。')
      return
    }
    if (nextFile.size > MAX_PDF_BYTES) {
      setError('PDF 不能超过 50 MiB。')
      return
    }
    resetRunState()
    file.value = nextFile
    error.value = null
  }

  function toggleField(fieldName: FieldName): void {
    const index = selectedFields.value.indexOf(fieldName)
    if (index >= 0) selectedFields.value.splice(index, 1)
    else selectedFields.value.push(fieldName)
  }

  async function submit(): Promise<void> {
    if (!canSubmit.value || !file.value) return
    clearPoll()
    phase.value = 'submitting'
    error.value = null
    requestId.value = null
    results.value = null
    try {
      paper.value = await client.uploadPaper(file.value)
      idempotencyKey ??= crypto.randomUUID()
      task.value = await client.createTask(
        {
          paper_id: paper.value.paper_id,
          instruction: instruction.value.trim(),
          requested_fields: [...selectedFields.value],
          filters: [],
        },
        idempotencyKey,
      )
      phase.value = 'running'
      await refresh()
    } catch (cause) {
      captureError(cause)
    }
  }

  async function refresh(): Promise<void> {
    if (!task.value) return
    clearPoll()
    try {
      progress.value = await client.getTaskStatus(task.value.task_id)
      if (TERMINAL_STATUSES.has(progress.value.status)) {
        results.value = await client.getTaskResults(task.value.task_id)
        phase.value = 'done'
        return
      }
      phase.value = 'running'
      pollTimer = setTimeout(() => void refresh(), pollIntervalMs)
    } catch (cause) {
      captureError(cause)
    }
  }

  function reset(): void {
    clearPoll()
    file.value = null
    instruction.value = '抽取文献中的催化反应条件、性能指标，并为每个字段返回页码和原文证据。'
    selectedFields.value = [...DEFAULT_FIELDS]
    resetRunState()
    error.value = null
    requestId.value = null
  }

  function resetRunState(): void {
    clearPoll()
    paper.value = null
    task.value = null
    progress.value = null
    results.value = null
    phase.value = 'idle'
    idempotencyKey = null
  }

  function setError(message: string): void {
    error.value = message
    phase.value = 'error'
  }

  function captureError(cause: unknown): void {
    if (cause instanceof ApiRequestError) requestId.value = cause.requestId
    setError(cause instanceof Error ? cause.message : '发生未知错误，请稍后重试。')
  }

  function clearPoll(): void {
    if (pollTimer !== null) clearTimeout(pollTimer)
    pollTimer = null
  }

  onUnmounted(clearPoll)

  return {
    file,
    instruction,
    selectedFields,
    paper,
    task,
    progress,
    results,
    phase,
    error,
    requestId,
    canSubmit,
    setFile,
    toggleField,
    submit,
    refresh,
    reset,
  }
}
