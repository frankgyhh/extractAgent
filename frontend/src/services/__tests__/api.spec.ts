import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { HttpChemExtractClient } from '@/services/api'

describe('HttpChemExtractClient', () => {
  const fetchMock = vi.fn<typeof fetch>()

  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    fetchMock.mockReset()
  })

  it('uploads the PDF as multipart form data', async () => {
    fetchMock.mockResolvedValue(
      new Response(
        JSON.stringify({
          paper_id: 'paper-1',
          file_name: 'study.pdf',
          status: 'uploaded',
          page_count: null,
          index_version: null,
          warnings: [],
          deduplicated: false,
        }),
        { status: 201, headers: { 'Content-Type': 'application/json' } },
      ),
    )
    const client = new HttpChemExtractClient('http://api.test')
    const file = new File(['%PDF-1.7'], 'study.pdf', { type: 'application/pdf' })

    const result = await client.uploadPaper(file)

    expect(result.paper_id).toBe('paper-1')
    const [url, request] = fetchMock.mock.calls[0] ?? []
    expect(url).toBe('http://api.test/api/v1/papers')
    expect(request?.method).toBe('POST')
    expect(request?.body).toBeInstanceOf(FormData)
    const formData = request?.body
    if (!(formData instanceof FormData)) throw new Error('Expected multipart form data')
    expect(formData.get('file')).toBe(file)
  })

  it('sends the idempotency key when creating a task', async () => {
    fetchMock.mockResolvedValue(
      new Response(
        JSON.stringify({
          task_id: 'task-1',
          paper_id: 'paper-1',
          status: 'queued',
          queue_message_id: 'message-1',
          deduplicated: false,
        }),
        { status: 202, headers: { 'Content-Type': 'application/json' } },
      ),
    )
    const client = new HttpChemExtractClient()

    await client.createTask(
      {
        paper_id: 'paper-1',
        instruction: 'extract conversion',
        requested_fields: ['conversion'],
        filters: [],
      },
      'request-key-123',
    )

    const [, request] = fetchMock.mock.calls[0] ?? []
    expect(new Headers(request?.headers).get('Idempotency-Key')).toBe('request-key-123')
  })

  it('sends conversation context through the Agent message endpoint', async () => {
    fetchMock.mockResolvedValue(
      new Response(
        JSON.stringify({
          session_id: 'session-1',
          message_id: 'reply-message-1',
          intent: 'capabilities',
          skill: 'capability_guide',
          reply: 'Supported fields',
          task: null,
          stage: 'idle',
          plan: null,
          suggestions: [],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    )
    const client = new HttpChemExtractClient()

    await client.sendAgentMessage({
      session_id: 'session-1',
      message_id: 'message-1',
      message: '你能抽取什么？',
    })

    const [url, request] = fetchMock.mock.calls[0] ?? []
    expect(url).toBe('/api/v1/agent/messages')
    expect(request?.method).toBe('POST')
    expect(JSON.parse(String(request?.body))).toMatchObject({
      session_id: 'session-1',
      message: '你能抽取什么？',
    })
  })

  it('loads the durable conversation list for the sidebar', async () => {
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify({ sessions: [] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    const client = new HttpChemExtractClient()

    await client.listAgentSessions()

    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/v1/agent/sessions')
  })

  it('preserves structured backend error details', async () => {
    fetchMock.mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: {
            code: 'runtime_unavailable',
            message: 'Redis is unavailable',
            request_id: 'req-123',
          },
        }),
        { status: 503, headers: { 'Content-Type': 'application/json' } },
      ),
    )

    const promise = new HttpChemExtractClient().getHealth()

    await expect(promise).rejects.toMatchObject({
      code: 'runtime_unavailable',
      status: 503,
      requestId: 'req-123',
      message: 'Redis is unavailable',
    })
  })
})
