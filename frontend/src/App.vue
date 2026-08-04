<script setup lang="ts">
import { onMounted, ref } from 'vue'

import AgentChatPanel from '@/components/AgentChatPanel.vue'
import ResultsPanel from '@/components/ResultsPanel.vue'
import SystemHeader from '@/components/SystemHeader.vue'
import TaskProgressPanel from '@/components/TaskProgressPanel.vue'
import { useAgentConversation } from '@/composables/useAgentConversation'
import { apiClient } from '@/services/api'
import type { HealthResponse } from '@/types/api'

const workflow = useAgentConversation(apiClient)
const health = ref<HealthResponse | null>(null)
const checkingHealth = ref(true)

onMounted(async () => {
  try {
    health.value = await apiClient.getHealth()
  } catch {
    health.value = { status: 'degraded', dependencies: {} }
  } finally {
    checkingHealth.value = false
  }
})
</script>

<template>
  <div class="app-shell">
    <SystemHeader :health="health" :checking="checkingHealth" />

    <main class="agent-main">
      <section class="agent-intro">
        <div>
          <p class="eyebrow">MULTIMODAL · AGENTIC RAG · EVIDENCE FIRST</p>
          <h2>用对话驱动<br /><em>化学文献抽取</em></h2>
        </div>
        <p>上传论文只是提供上下文。字段定义、筛选、重试、证据追问与导出，全部从对话进入。</p>
      </section>

      <div class="conversation-layout">
        <aside class="agent-sidebar panel">
          <button class="new-session-button" type="button" @click="workflow.reset">
            ＋ 新建会话
          </button>
          <div class="sidebar-section">
            <span>AVAILABLE SKILLS</span>
            <ul>
              <li>
                <i>01</i><span><strong>能力说明</strong><small>capability_guide</small></span>
              </li>
              <li>
                <i>02</i><span><strong>实验抽取</strong><small>experiment_extraction</small></span>
              </li>
              <li>
                <i>03</i><span><strong>证据追溯</strong><small>evidence_trace</small></span>
              </li>
              <li>
                <i>04</i><span><strong>结果导出</strong><small>result_export</small></span>
              </li>
            </ul>
          </div>
          <div class="sidebar-chain">
            <span>EXECUTION</span>
            <p>Prompt → Skill → LangGraph → MCP → Evidence</p>
          </div>
        </aside>

        <div class="chat-column">
          <AgentChatPanel
            :messages="workflow.messages.value"
            :draft="workflow.draft.value"
            :file="workflow.file.value"
            :phase="workflow.phase.value"
            :can-send="workflow.canSend.value"
            :session-id="workflow.sessionId.value"
            @draft="workflow.draft.value = $event"
            @file="workflow.setFile"
            @send="workflow.send"
          />
          <ResultsPanel
            v-if="workflow.results.value"
            :results="workflow.results.value"
            :client="apiClient"
          />
        </div>

        <div class="context-column">
          <TaskProgressPanel
            :paper="workflow.paper.value"
            :progress="workflow.progress.value"
            :plan="workflow.plan.value"
            :conversation-stage="workflow.conversationStage.value"
          />
          <aside class="boundary-note">
            <span>ENGINEERING BOUNDARY</span>
            <p>FastAPI 仅接收请求；PDF、OCR、RAG 与 Agent 由 Redis 队列后的独立 Worker 执行。</p>
          </aside>
        </div>
      </div>
    </main>

    <footer>
      <span>ChemExtract Agent</span>
      <span>Evidence-grounded chemical literature extraction</span>
    </footer>
  </div>
</template>
