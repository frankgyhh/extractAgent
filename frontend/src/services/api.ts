import type {
  AgentMessageRequest,
  AgentMessageResponse,
  ApiErrorDetail,
  CreateTaskRequest,
  ConversationSessionResponse,
  ConversationSessionListResponse,
  HealthResponse,
  PaperResponse,
  TaskAcceptedResponse,
  TaskResultsResponse,
  TaskStatusResponse,
} from '@/types/api'

export class ApiRequestError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId: string | null

  constructor(
    message: string,
    status: number,
    code = 'request_error',
    requestId: string | null = null,
  ) {
    super(message)
    this.name = 'ApiRequestError'
    this.status = status
    this.code = code
    this.requestId = requestId
  }
}

export interface ChemExtractClient {
  uploadPaper(file: File): Promise<PaperResponse>
  getPaper(paperId: string): Promise<PaperResponse>
  createTask(payload: CreateTaskRequest, idempotencyKey: string): Promise<TaskAcceptedResponse>
  getTaskStatus(taskId: string): Promise<TaskStatusResponse>
  getTaskResults(taskId: string): Promise<TaskResultsResponse>
  getHealth(): Promise<HealthResponse>
  sendAgentMessage(payload: AgentMessageRequest): Promise<AgentMessageResponse>
  getAgentSession(sessionId: string): Promise<ConversationSessionResponse>
  listAgentSessions(): Promise<ConversationSessionListResponse>
  exportUrl(taskId: string, format: 'json' | 'xlsx'): string
}

export class HttpChemExtractClient implements ChemExtractClient {
  constructor(private readonly baseUrl = import.meta.env.VITE_API_BASE_URL ?? '') {}

  async uploadPaper(file: File): Promise<PaperResponse> {
    const body = new FormData()
    body.append('file', file)
    return this.request<PaperResponse>('/api/v1/papers', { method: 'POST', body })
  }

  async getPaper(paperId: string): Promise<PaperResponse> {
    return this.request<PaperResponse>(`/api/v1/papers/${encodeURIComponent(paperId)}`)
  }

  async createTask(
    payload: CreateTaskRequest,
    idempotencyKey: string,
  ): Promise<TaskAcceptedResponse> {
    return this.request<TaskAcceptedResponse>('/api/v1/tasks', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Idempotency-Key': idempotencyKey,
      },
      body: JSON.stringify(payload),
    })
  }

  async getTaskStatus(taskId: string): Promise<TaskStatusResponse> {
    return this.request<TaskStatusResponse>(`/api/v1/tasks/${encodeURIComponent(taskId)}`)
  }

  async getTaskResults(taskId: string): Promise<TaskResultsResponse> {
    return this.request<TaskResultsResponse>(`/api/v1/tasks/${encodeURIComponent(taskId)}/results`)
  }

  async getHealth(): Promise<HealthResponse> {
    return this.request<HealthResponse>('/health/ready')
  }

  async sendAgentMessage(payload: AgentMessageRequest): Promise<AgentMessageResponse> {
    return this.request<AgentMessageResponse>('/api/v1/agent/messages', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  }

  async getAgentSession(sessionId: string): Promise<ConversationSessionResponse> {
    return this.request<ConversationSessionResponse>(
      `/api/v1/agent/sessions/${encodeURIComponent(sessionId)}`,
    )
  }

  async listAgentSessions(): Promise<ConversationSessionListResponse> {
    return this.request<ConversationSessionListResponse>('/api/v1/agent/sessions')
  }

  exportUrl(taskId: string, format: 'json' | 'xlsx'): string {
    return `${this.baseUrl}/api/v1/tasks/${encodeURIComponent(taskId)}/exports/${format}`
  }

  private async request<T>(path: string, init?: RequestInit): Promise<T> {
    let response: Response
    try {
      response = await fetch(`${this.baseUrl}${path}`, init)
    } catch {
      throw new ApiRequestError('无法连接后端服务，请确认 API 已启动。', 0, 'network_error')
    }

    if (!response.ok) {
      let detail: ApiErrorDetail | null = null
      try {
        const payload = (await response.json()) as { detail?: ApiErrorDetail | string }
        if (payload.detail && typeof payload.detail === 'object') detail = payload.detail
        if (typeof payload.detail === 'string') {
          detail = { code: 'request_error', message: payload.detail, request_id: 'unavailable' }
        }
      } catch {
        // Non-JSON gateway and proxy errors are converted to a stable client error below.
      }
      throw new ApiRequestError(
        detail?.message ?? `请求失败（HTTP ${response.status}）`,
        response.status,
        detail?.code,
        detail?.request_id,
      )
    }

    return (await response.json()) as T
  }
}

export const apiClient = new HttpChemExtractClient()
