<script setup lang="ts">
import { computed } from 'vue'

import { FIELD_LABELS } from '@/constants/fields'
import type {
  ConversationStage,
  ExtractionRequestDraft,
  PaperResponse,
  TaskStatusResponse,
} from '@/types/api'
import { STATUS_LABELS } from '@/utils/format'

const props = defineProps<{
  paper: PaperResponse | null
  progress: TaskStatusResponse | null
  plan: ExtractionRequestDraft | null
  conversationStage: ConversationStage
}>()

const stages = [
  { id: 'parsing', label: '文档解析', detail: '原生文本 / PaddleOCR' },
  { id: 'indexing', label: '证据索引', detail: 'Chroma + BM25' },
  { id: 'extracting', label: 'Agent 抽取', detail: 'DeepSeek ReAct + MCP' },
  { id: 'validating', label: '字段校验', detail: 'Pydantic + 证据约束' },
]

const currentIndex = computed(() => {
  const status = props.progress?.status
  if (!status || status === 'queued') return -1
  if (
    ['completed', 'completed_with_review', 'needs_clarification', 'unsupported', 'failed'].includes(
      status,
    )
  ) {
    return stages.length
  }
  return stages.findIndex((stage) => stage.id === status)
})
</script>

<template>
  <section class="progress-card panel">
    <div class="section-heading compact">
      <div>
        <span class="step-kicker">02 · AGENT WORKFLOW</span>
        <h2>任务执行链路</h2>
      </div>
      <span v-if="progress" class="status-badge" :data-status="progress.status">
        {{ STATUS_LABELS[progress.status] }}
      </span>
    </div>

    <div v-if="paper" class="paper-summary">
      <div class="document-glyph">⌁</div>
      <div>
        <strong>{{ paper.file_name }}</strong>
        <small>
          Paper ID · {{ paper.paper_id.slice(0, 18) }}…
          <template v-if="paper.deduplicated"> · 已复用上传文件</template>
        </small>
      </div>
    </div>

    <div v-if="plan" class="plan-preview">
      <div class="plan-preview-heading">
        <span>
          {{
            conversationStage === 'awaiting_confirmation'
              ? 'CHECKPOINT · 等待确认'
              : 'CHECKPOINT · 已确认计划'
          }}
        </span>
        <strong>{{ plan.uses_default_fields ? '默认字段方案' : '自定义字段方案' }}</strong>
      </div>
      <div class="plan-field-list">
        <span v-for="field in plan.requested_fields" :key="field">
          {{ FIELD_LABELS[field] }}
        </span>
      </div>
      <small>
        {{ plan.filters.length ? `${plan.filters.length} 个筛选条件` : '无筛选条件' }} ·
        {{
          conversationStage === 'awaiting_confirmation'
            ? '确认前不会启动 Worker'
            : '失败恢复时复用此计划'
        }}
      </small>
    </div>

    <div v-else-if="conversationStage === 'idle' && paper" class="plan-empty">
      PDF 已绑定到会话。请通过对话询问能力或生成抽取计划。
    </div>

    <div v-if="progress" class="progress-meter">
      <div class="progress-copy">
        <strong>{{ progress.percent }}%</strong>
        <span>{{ progress.message ?? STATUS_LABELS[progress.status] }}</span>
      </div>
      <div class="progress-track">
        <span :style="{ width: `${progress.percent}%` }"></span>
      </div>
    </div>

    <ol class="stage-list">
      <li
        v-for="(stage, index) in stages"
        :key="stage.id"
        :class="{ active: index === currentIndex, complete: index < currentIndex }"
      >
        <span class="stage-index">{{
          index < currentIndex ? '✓' : String(index + 1).padStart(2, '0')
        }}</span>
        <span>
          <strong>{{ stage.label }}</strong>
          <small>{{ stage.detail }}</small>
        </span>
      </li>
    </ol>

    <div v-if="!progress && !plan" class="workflow-empty">
      <p>任务启动后，这里会显示独立 Worker 的实时执行阶段。</p>
      <span>API 接收任务</span><i>→</i><span>Redis 队列</span><i>→</i><span>Worker 执行</span>
    </div>
  </section>
</template>
