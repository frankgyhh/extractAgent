import { computed, onMounted, onUnmounted, ref } from 'vue'

import { ApiRequestError, apiClient, type ChemExtractClient } from '@/services/api'
import type {
  PaperResponse,
  ConversationSessionSummary,
  ConversationStage,
  ExtractionRequestDraft,
  TaskAcceptedResponse,
  TaskResultsResponse,
  TaskStatus,
  TaskStatusResponse,
} from '@/types/api'

const MAX_PDF_BYTES = 50 * 1024 * 1024
const SESSION_STORAGE_KEY = 'chemextract-agent-session-id'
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

function newSessionId(): string {
  return `session-${crypto.randomUUID()}`
}

function initialSessionId(): string {
  if (typeof window === 'undefined') return newSessionId()
  return window.localStorage.getItem(SESSION_STORAGE_KEY) ?? newSessionId()
}

export function useAgentConversation(client: ChemExtractClient = apiClient, pollIntervalMs = 1500) {
  const sessionId = ref(initialSessionId())
  const messages = ref<ChatMessage[]>([welcomeMessage()])
  const draft = ref('')
  const file = ref<File | null>(null)
  const paper = ref<PaperResponse | null>(null)
  const task = ref<TaskAcceptedResponse | null>(null)
  const progress = ref<TaskStatusResponse | null>(null)
  const results = ref<TaskResultsResponse | null>(null)
  const plan = ref<ExtractionRequestDraft | null>(null)
  const conversationStage = ref<ConversationStage>('idle')
  const sessions = ref<ConversationSessionSummary[]>([])
  const loadingSessions = ref(false)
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
    const sendingSessionId = sessionId.value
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
      if (file.value && !paper.value) {
        const uploadedPaper = await client.uploadPaper(file.value)
        if (sessionId.value !== sendingSessionId) return
        paper.value = uploadedPaper
      }
      const response = await client.sendAgentMessage({
        session_id: sendingSessionId,
        message_id: messageId,
        message: content,
        paper_id: paper.value?.paper_id,
        task_id: task.value?.task_id,
      })
      if (sessionId.value !== sendingSessionId) return
      messages.value.push({
        id: response.message_id,
        role: 'assistant',
        content: response.reply,
        skill: response.skill,
        suggestions: response.suggestions,
      })
      plan.value = response.plan
      conversationStage.value = response.stage
      await refreshSessions()
      if (response.task) {
        task.value = response.task
        results.value = null
        progress.value = null
        announcedTaskId = null
        phase.value = 'running'
        await refresh()
      } else {
        phase.value =
          response.stage === 'running'
            ? 'running'
            : task.value && !results.value
              ? 'running'
              : results.value
                ? 'done'
                : 'idle'
      }
    } catch (cause) {
      captureError(cause)
    }
  }

  async function refresh(): Promise<void> {
    if (!task.value) return
    const refreshingSessionId = sessionId.value
    const refreshingTaskId = task.value.task_id
    clearPoll()
    try {
      const nextProgress = await client.getTaskStatus(refreshingTaskId)
      if (
        sessionId.value !== refreshingSessionId ||
        task.value?.task_id !== refreshingTaskId
      ) {
        return
      }
      progress.value = nextProgress
      if (TERMINAL_STATUSES.has(progress.value.status)) {
        const nextResults = await client.getTaskResults(refreshingTaskId)
        if (
          sessionId.value !== refreshingSessionId ||
          task.value?.task_id !== refreshingTaskId
        ) {
          return
        }
        results.value = nextResults
        phase.value = 'done'
        conversationStage.value =
          progress.value.status === 'completed' || progress.value.status === 'completed_with_review'
            ? 'completed'
            : progress.value.status === 'failed'
              ? 'retryable_failed'
              : 'needs_review'
        announceCompletion()
        await refreshSessions()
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
    const failed = progress.value.status === 'failed'
    const content =
      progress.value.status === 'completed' || progress.value.status === 'completed_with_review'
        ? `抽取任务已经完成，共生成 ${recordCount} 条实验记录。你可以继续追问字段证据，或导出 JSON / Excel。`
        : failed
          ? '任务执行失败，但原 PDF 和已确认的抽取计划仍然保留。修复问题后发送“继续”即可从安全节点重新执行。'
          : `任务以 ${progress.value.status} 状态结束。你可以补充要求后让我重新执行。`
    messages.value.push({
      id: `completion-${task.value.task_id}`,
      role: 'assistant',
      skill: 'task_completion',
      content,
      suggestions: failed ? ['继续', '查看失败原因'] : ['转化率的证据在哪一页？', '导出 Excel'],
    })
  }

  function newSession(): void {
    clearPoll()
    sessionId.value = newSessionId()
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(SESSION_STORAGE_KEY, sessionId.value)
    }
    messages.value = [welcomeMessage()]
    draft.value = ''
    file.value = null
    paper.value = null
    task.value = null
    progress.value = null
    results.value = null
    plan.value = null
    conversationStage.value = 'idle'
    phase.value = 'idle'
    requestId.value = null
    announcedTaskId = null
  }

  const reset = newSession

  function clearTaskContext(): void {
    clearPoll()
    paper.value = null
    task.value = null
    progress.value = null
    results.value = null
    plan.value = null
    conversationStage.value = 'idle'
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

  async function refreshSessions(): Promise<void> {
    loadingSessions.value = true
    try {
      sessions.value = (await client.listAgentSessions()).sessions
    } catch {
      // Conversation history is secondary to the active chat and may be retried later.
    } finally {
      loadingSessions.value = false
    }
  }

  async function selectSession(nextSessionId: string): Promise<void> {
    if (nextSessionId === sessionId.value) return
    clearPoll()
    sessionId.value = nextSessionId
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(SESSION_STORAGE_KEY, sessionId.value)
    }
    await restoreSession()
  }

  async function restoreSession(): Promise<void> {
    const restoringSessionId = sessionId.value
    clearPoll()
    messages.value = [welcomeMessage()]
    draft.value = ''
    file.value = null
    paper.value = null
    task.value = null
    progress.value = null
    results.value = null
    plan.value = null
    conversationStage.value = 'idle'
    phase.value = 'idle'
    requestId.value = null
    announcedTaskId = null
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(SESSION_STORAGE_KEY, sessionId.value)
    }
    try {
      const snapshot = await client.getAgentSession(restoringSessionId)
      if (sessionId.value !== restoringSessionId) return
      conversationStage.value = snapshot.stage
      plan.value = snapshot.plan
      if (snapshot.messages.length > 0) {
        messages.value = snapshot.messages.map((message) => ({
          id: message.message_id,
          role: message.role,
          content: message.content,
          skill: message.skill ?? undefined,
        }))
      }
      if (snapshot.active_paper_id) {
        const restoredPaper = await client.getPaper(snapshot.active_paper_id)
        if (sessionId.value !== restoringSessionId) return
        paper.value = restoredPaper
      }
      if (snapshot.active_task_id && snapshot.active_paper_id) {
        task.value = {
          task_id: snapshot.active_task_id,
          paper_id: snapshot.active_paper_id,
          status: 'queued',
          attempt_count: 0,
          queue_message_id: 'restored-session',
          deduplicated: true,
        }
        phase.value = 'running'
        await refresh()
      }
    } catch (cause) {
      if (cause instanceof ApiRequestError && cause.status === 404) return
      captureError(cause)
    }
  }

  onMounted(() => {
    void refreshSessions().catch(() => undefined)
    void restoreSession()
  })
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
    plan,
    conversationStage,
    sessions,
    loadingSessions,
    phase,
    requestId,
    canSend,
    setFile,
    send,
    refresh,
    reset,
    newSession,
    selectSession,
    refreshSessions,
    restoreSession,
  }
}
