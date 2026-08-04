<script setup lang="ts">
import { onMounted, ref } from 'vue'

import AgentChatPanel from '@/components/AgentChatPanel.vue'
import ResultsPanel from '@/components/ResultsPanel.vue'
import SessionSidebar from '@/components/SessionSidebar.vue'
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
        <SessionSidebar
          :sessions="workflow.sessions.value"
          :current-session-id="workflow.sessionId.value"
          :loading="workflow.loadingSessions.value"
          @new-session="workflow.newSession"
          @select-session="workflow.selectSession"
        />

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
