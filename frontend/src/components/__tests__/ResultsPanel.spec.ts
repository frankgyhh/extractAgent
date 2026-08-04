import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

import ResultsPanel from '@/components/ResultsPanel.vue'
import type { ChemExtractClient } from '@/services/api'
import type { TaskResultsResponse } from '@/types/api'

const client: ChemExtractClient = {
  uploadPaper: vi.fn<ChemExtractClient['uploadPaper']>(),
  getPaper: vi.fn<ChemExtractClient['getPaper']>(),
  createTask: vi.fn<ChemExtractClient['createTask']>(),
  getTaskStatus: vi.fn<ChemExtractClient['getTaskStatus']>(),
  getTaskResults: vi.fn<ChemExtractClient['getTaskResults']>(),
  getHealth: vi.fn<ChemExtractClient['getHealth']>(),
  sendAgentMessage: vi.fn<ChemExtractClient['sendAgentMessage']>(),
  getAgentSession: vi.fn<ChemExtractClient['getAgentSession']>(),
  listAgentSessions: vi.fn<ChemExtractClient['listAgentSessions']>(),
  exportUrl: (taskId, format) => `/api/v1/tasks/${taskId}/exports/${format}`,
}

const results: TaskResultsResponse = {
  task_id: 'task-1',
  paper_id: 'paper-1',
  status: 'completed',
  records: [
    {
      experiment_id: 'experiment-1',
      paper_id: 'paper-1',
      experiment_label: 'Entry 3',
      fields: [
        {
          field_name: 'conversion',
          value: {
            kind: 'quantity',
            raw_value: '87%',
            value: 87,
            unit: '%',
            normalized_value: 87,
            normalized_unit: '%',
          },
          status: 'extracted',
          confidence: 0.92,
          issues: [],
          extractor: 'deepseek',
          evidence: [
            {
              evidence_id: 'evidence-1',
              paper_id: 'paper-1',
              chunk_id: 'chunk-5',
              page: 7,
              source_type: 'table',
              evidence_text: 'The conversion reached 87%.',
              confidence: 0.95,
              parser: 'camelot',
              table_id: 'table-2',
              bbox: null,
            },
          ],
        },
      ],
      linked_local_record_ids: ['local-1'],
      confidence: 0.92,
      needs_review: false,
    },
  ],
}

describe('ResultsPanel', () => {
  it('renders fields, exports, and traceable evidence', async () => {
    const wrapper = mount(ResultsPanel, { props: { results, client } })

    expect(wrapper.text()).toContain('Entry 3')
    expect(wrapper.text()).toContain('87 %')
    expect(wrapper.get('a[href="/api/v1/tasks/task-1/exports/xlsx"]').attributes('href')).toBe(
      '/api/v1/tasks/task-1/exports/xlsx',
    )

    await wrapper.get('.evidence-button').trigger('click')

    expect(wrapper.text()).toContain('第 7 页')
    expect(wrapper.text()).toContain('The conversion reached 87%.')
    expect(wrapper.text()).toContain('chunk-5')
  })
})
