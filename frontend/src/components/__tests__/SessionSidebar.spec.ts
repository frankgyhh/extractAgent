import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import SessionSidebar from '@/components/SessionSidebar.vue'

describe('SessionSidebar', () => {
  it('renders durable sessions and emits new/select actions', async () => {
    const wrapper = mount(SessionSidebar, {
      props: {
        currentSessionId: 'session-1',
        loading: false,
        sessions: [
          {
            session_id: 'session-1',
            title: 'Cimino 催化剂抽取',
            stage: 'retryable_failed',
            active_paper_id: 'paper-1',
            active_task_id: 'task-1',
            last_message: '任务失败，可以继续恢复',
            updated_at: '2026-08-04T17:00:00Z',
          },
          {
            session_id: 'session-2',
            title: '产率证据检索',
            stage: 'completed',
            active_paper_id: 'paper-2',
            active_task_id: 'task-2',
            last_message: '已经完成抽取',
            updated_at: '2026-08-03T17:00:00Z',
          },
        ],
      },
    })

    expect(wrapper.text()).toContain('Cimino 催化剂抽取')
    expect(wrapper.text()).toContain('可恢复')
    expect(wrapper.findAll('.session-item')).toHaveLength(2)
    expect(wrapper.find('.session-item.active').text()).toContain('Cimino')

    await wrapper.findAll('.session-item')[1]?.trigger('click')
    await wrapper.get('.new-session-button').trigger('click')

    expect(wrapper.emitted('selectSession')).toEqual([['session-2']])
    expect(wrapper.emitted('newSession')).toEqual([[]])
  })
})
