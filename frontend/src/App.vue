<script setup lang="ts">
import { onMounted, ref } from 'vue'

import ResultsPanel from '@/components/ResultsPanel.vue'
import SystemHeader from '@/components/SystemHeader.vue'
import TaskProgressPanel from '@/components/TaskProgressPanel.vue'
import UploadTaskPanel from '@/components/UploadTaskPanel.vue'
import { useExtractionTask } from '@/composables/useExtractionTask'
import { apiClient } from '@/services/api'
import type { HealthResponse } from '@/types/api'

const workflow = useExtractionTask(apiClient)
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

    <main>
      <section class="hero-copy">
        <p class="eyebrow">MULTIMODAL · AGENTIC RAG · EVIDENCE FIRST</p>
        <h2>从化学论文到<br /><em>可追溯</em>实验数据</h2>
        <p>
          自适应解析数字型与扫描型 PDF。Agent 根据自然语言目标检索正文和表格，
          生成带页码、原文片段与置信度的结构化记录。
        </p>
        <div class="architecture-strip" aria-label="系统处理链路">
          <span>PDF / OCR</span><i>→</i><span>Hybrid RAG</span><i>→</i><span>DeepSeek ReAct</span
          ><i>→</i><span>Evidence</span>
        </div>
      </section>

      <div class="workspace-grid">
        <UploadTaskPanel
          :file="workflow.file.value"
          :instruction="workflow.instruction.value"
          :selected-fields="workflow.selectedFields.value"
          :phase="workflow.phase.value"
          :can-submit="workflow.canSubmit.value"
          @file="workflow.setFile"
          @instruction="workflow.instruction.value = $event"
          @toggle-field="workflow.toggleField"
          @submit="workflow.submit"
          @reset="workflow.reset"
        />

        <div class="side-stack">
          <TaskProgressPanel :paper="workflow.paper.value" :progress="workflow.progress.value" />

          <aside v-if="workflow.error.value" class="error-card panel" role="alert">
            <span class="error-mark">!</span>
            <div>
              <strong>任务未能继续</strong>
              <p>{{ workflow.error.value }}</p>
              <small v-if="workflow.requestId.value"
                >Request ID · {{ workflow.requestId.value }}</small
              >
              <button
                v-if="workflow.task.value"
                class="text-button"
                type="button"
                @click="workflow.refresh"
              >
                重新查询任务
              </button>
            </div>
          </aside>

          <aside class="boundary-note">
            <span>ENGINEERING BOUNDARY</span>
            <p>FastAPI 仅接收请求；PDF、OCR、RAG 与 Agent 由 Redis 队列后的独立 Worker 执行。</p>
          </aside>
        </div>
      </div>

      <ResultsPanel
        v-if="workflow.results.value"
        :results="workflow.results.value"
        :client="apiClient"
      />
    </main>

    <footer>
      <span>ChemExtract Agent</span>
      <span>Evidence-grounded chemical literature extraction</span>
    </footer>
  </div>
</template>
