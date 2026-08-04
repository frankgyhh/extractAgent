import { computed, onUnmounted, ref } from 'vue'

import { ApiRequestError, apiClient, type ChemExtractClient } from '@/services/api'
import type {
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

export type ConversationPhase = 'idle' | 'submitting' | 'running' | 'done' | 'error'
export type ChatRole = 'user' | 'assistant'

export interface ChatMessage {
  id: string
  role: ChatRole
  content: string
  skill?: string
  attachmentName?: string
  suggestions?: string[]
  error?: boolean
}

function welcomeMessage(): ChatMessage {
  return {
    id: 'welcome',
    role: 'assistant',
    skill: 'capability_guide',
    content:
      '你好，我是 ChemExtract Agent。你可以先问我能抽取什么，也可以附加一篇化学论文 PDF，直接告诉我需要的字段、筛选条件和证据要求。',
    suggestions: ['我能抽取哪些字段？', '系统如何处理扫描型 PDF？'],
  }
}

export function useAgentConversation(client: ChemExtractClient = apiClient, pollIntervalMs = 1500) {
  const sessionId = ref(`session-${crypto.randomUUID()}`)
  const messages = ref<ChatMessage[]>([welcomeMessage()])
  const draft = ref('')
  const file = ref<File | null>(null)
  const paper = ref<PaperResponse | null>(null)
  const task = ref<TaskAcceptedResponse | null>(null)
  const progress = ref<TaskStatusResponse | null>(null)
  const results = ref<TaskResultsResponse | null>(null)
  const phase = ref<ConversationPhase>('idle')
  const requestId = ref<string | null>(null)
  let pollTimer: ReturnType<typeof setTimeout> | null = null
  let announcedTaskId: string | null = null

  const canSend = computed(() => draft.value.trim().length > 0 && phase.value !== 'submitting')

  function setFile(nextFile: File | null): void {
    if (!nextFile) {
      file.value = null
      return
    }
    if (nextFile.type !== 'application/pdf' && !nextFile.name.toLowerCase().endsWith('.pdf')) {
      addError('请选择 PDF 文件。')
      return
    }
    if (nextFile.size > MAX_PDF_BYTES) {
      addError('PDF 不能超过 50 MiB。')
      return
    }
    clearTaskContext()
    file.value = nextFile
  }

  async function send(override?: string): Promise<void> {
    const content = (override ?? draft.value).trim()
    if (!content || phase.value === 'submitting') return
    draft.value = ''
    const messageId = `message-${crypto.randomUUID()}`
    const attachmentName = file.value && !paper.value ? file.value.name : undefined
    messages.value.push({
      id: messageId,
      role: 'user',
      content,
      attachmentName,
    })
    phase.value = 'submitting'
    requestId.value = null

    try {
      if (file.value && !paper.value) paper.value = await client.uploadPaper(file.value)
      const response = await client.sendAgentMessage({
        session_id: sessionId.value,
        message_id: messageId,
        message: content,
        paper_id: paper.value?.paper_id,
        task_id: task.value?.task_id,
      })
      messages.value.push({
        id: response.message_id,
        role: 'assistant',
        content: response.reply,
        skill: response.skill,
        suggestions: response.suggestions,
      })
      if (response.task) {
        task.value = response.task
        results.value = null
        progress.value = null
        announcedTaskId = null
        phase.value = 'running'
        await refresh()
      } else {
        phase.value = task.value && !results.value ? 'running' : results.value ? 'done' : 'idle'
      }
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
        announceCompletion()
        return
      }
      phase.value = 'running'
      pollTimer = setTimeout(() => void refresh(), pollIntervalMs)
    } catch (cause) {
      captureError(cause)
    }
  }

  function announceCompletion(): void {
    if (!task.value || !progress.value || announcedTaskId === task.value.task_id) return
    announcedTaskId = task.value.task_id
    const recordCount = results.value?.records.length ?? 0
    const content =
      progress.value.status === 'completed' || progress.value.status === 'completed_with_review'
        ? `抽取任务已经完成，共生成 ${recordCount} 条实验记录。你可以继续追问字段证据，或导出 JSON / Excel。`
        : `任务以 ${progress.value.status} 状态结束。你可以补充要求后让我重新执行。`
    messages.value.push({
      id: `completion-${task.value.task_id}`,
      role: 'assistant',
      skill: 'task_completion',
      content,
      suggestions: ['转化率的证据在哪一页？', '导出 Excel'],
    })
  }

  function reset(): void {
    clearPoll()
    sessionId.value = `session-${crypto.randomUUID()}`
    messages.value = [welcomeMessage()]
    draft.value = ''
    file.value = null
    paper.value = null
    task.value = null
    progress.value = null
    results.value = null
    phase.value = 'idle'
    requestId.value = null
    announcedTaskId = null
  }

  function clearTaskContext(): void {
    clearPoll()
    paper.value = null
    task.value = null
    progress.value = null
    results.value = null
    phase.value = 'idle'
    announcedTaskId = null
  }

  function addError(message: string): void {
    messages.value.push({
      id: `error-${crypto.randomUUID()}`,
      role: 'assistant',
      skill: 'error_boundary',
      content: message,
      error: true,
    })
    phase.value = 'error'
  }

  function captureError(cause: unknown): void {
    if (cause instanceof ApiRequestError) requestId.value = cause.requestId
    const suffix = requestId.value ? `\nRequest ID：${requestId.value}` : ''
    addError(`${cause instanceof Error ? cause.message : '发生未知错误，请稍后重试。'}${suffix}`)
  }

  function clearPoll(): void {
    if (pollTimer !== null) clearTimeout(pollTimer)
    pollTimer = null
  }

  onUnmounted(clearPoll)

  return {
    sessionId,
    messages,
    draft,
    file,
    paper,
    task,
    progress,
    results,
    phase,
    requestId,
    canSend,
    setFile,
    send,
    refresh,
    reset,
  }
}
