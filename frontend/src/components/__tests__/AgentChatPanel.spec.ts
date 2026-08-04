import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import AgentChatPanel from '@/components/AgentChatPanel.vue'

describe('AgentChatPanel', () => {
  it('renders skills and sends suggested conversational turns', async () => {
    const wrapper = mount(AgentChatPanel, {
      props: {
        messages: [
          {
            id: 'welcome',
            role: 'assistant',
            skill: 'capability_guide',
            content: '你可以问我能抽取什么。',
            suggestions: ['我能抽取哪些字段？'],
          },
        ],
        draft: '',
        file: null,
        phase: 'idle',
        canSend: false,
        sessionId: 'session-test-0001',
      },
    })

    expect(wrapper.text()).toContain('Skill · capability_guide')
    await wrapper.get('.message-suggestions button').trigger('click')
    expect(wrapper.emitted('send')).toEqual([['我能抽取哪些字段？']])
  })

  it('emits the composer draft and send action', async () => {
    const wrapper = mount(AgentChatPanel, {
      props: {
        messages: [],
        draft: '提取催化剂',
        file: null,
        phase: 'idle',
        canSend: true,
        sessionId: 'session-test-0002',
      },
    })

    await wrapper.get('textarea').setValue('提取催化剂和产率')
    await wrapper.get('.send-button').trigger('click')
    const draftEvents = wrapper.emitted('draft') ?? []
    expect(draftEvents[draftEvents.length - 1]).toEqual(['提取催化剂和产率'])
    expect(wrapper.emitted('send')).toEqual([[]])
  })
})
