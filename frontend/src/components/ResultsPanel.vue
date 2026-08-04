<script setup lang="ts">
import { computed, ref } from 'vue'

import type { ChemExtractClient } from '@/services/api'
import type { ExtractedField, TaskResultsResponse } from '@/types/api'
import {
  evidenceSource,
  fieldLabel,
  formatConfidence,
  formatFieldValue,
  STATUS_LABELS,
} from '@/utils/format'

const props = defineProps<{
  results: TaskResultsResponse
  client: ChemExtractClient
}>()

const expandedEvidence = ref(new Set<string>())
const extractedCount = computed(() =>
  props.results.records.reduce(
    (count, record) => count + record.fields.filter((field) => field.status === 'extracted').length,
    0,
  ),
)
const evidenceCount = computed(() =>
  props.results.records.reduce(
    (count, record) => count + record.fields.reduce((sum, field) => sum + field.evidence.length, 0),
    0,
  ),
)

function toggleEvidence(field: ExtractedField, experimentId: string): void {
  const key = `${experimentId}:${field.field_name}`
  const next = new Set(expandedEvidence.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expandedEvidence.value = next
}
</script>

<template>
  <section class="results-panel panel">
    <div class="results-heading">
      <div>
        <span class="step-kicker">03 · TRACEABLE RESULTS</span>
        <h2>结构化实验记录</h2>
        <p>
          {{ STATUS_LABELS[results.status] }} · {{ results.records.length }} 条实验 ·
          {{ extractedCount }} 个字段 · {{ evidenceCount }} 条证据
        </p>
      </div>
      <div
        v-if="['completed', 'completed_with_review'].includes(results.status)"
        class="export-actions"
      >
        <a :href="client.exportUrl(results.task_id, 'json')" class="secondary-button">导出 JSON</a>
        <a :href="client.exportUrl(results.task_id, 'xlsx')" class="primary-button small"
          >导出 Excel</a
        >
      </div>
    </div>

    <div v-if="results.records.length === 0" class="empty-results">
      <strong>当前没有可输出的实验记录</strong>
      <p>任务可能需要澄清、包含暂不支持的字段，或未在文献中找到符合要求的证据。</p>
    </div>

    <article
      v-for="(record, recordIndex) in results.records"
      :key="record.experiment_id"
      class="experiment-card"
    >
      <header>
        <div>
          <span class="record-number"
            >EXPERIMENT {{ String(recordIndex + 1).padStart(2, '0') }}</span
          >
          <h3>{{ record.experiment_label || record.experiment_id }}</h3>
        </div>
        <div class="record-meta">
          <span v-if="record.needs_review" class="review-badge">需要复核</span>
          <span>置信度 {{ formatConfidence(record.confidence) }}</span>
        </div>
      </header>

      <div v-if="record.anchor" class="record-anchor">
        <strong>关联锚点</strong>
        <span v-if="record.anchor.table_id">表格 {{ record.anchor.table_id }}</span>
        <span v-else>第 {{ record.anchor.pages.join('、') }} 页局部上下文</span>
        <span v-if="record.anchor.row_start != null">
          数据行 {{ record.anchor.row_start }}<template
            v-if="record.anchor.row_end !== record.anchor.row_start"
            >–{{ record.anchor.row_end }}</template
          >
        </span>
        <code>{{ record.anchor.anchor_id }}</code>
      </div>

      <div v-if="record.relationship_issues?.length" class="relationship-warning">
        <strong>以下候选值未通过实验关联校验</strong>
        <span v-for="issue in record.relationship_issues" :key="issue">{{ issue }}</span>
      </div>

      <div class="field-table">
        <div v-for="field in record.fields" :key="field.field_name" class="field-row">
          <div class="field-main">
            <div class="field-identity">
              <span>{{ fieldLabel(field.field_name) }}</span>
              <small>{{ field.field_name }}</small>
            </div>
            <strong class="field-value">{{ formatFieldValue(field.value) }}</strong>
            <span class="field-status" :data-status="field.status">{{ field.status }}</span>
            <span class="field-confidence">{{ formatConfidence(field.confidence) }}</span>
            <button
              class="evidence-button"
              type="button"
              :disabled="field.evidence.length === 0"
              @click="toggleEvidence(field, record.experiment_id)"
            >
              证据 {{ field.evidence.length }}
              <span aria-hidden="true">⌄</span>
            </button>
          </div>

          <div v-if="field.issues.length" class="field-issues">
            <span v-for="issue in field.issues" :key="issue">{{ issue }}</span>
          </div>

          <div
            v-if="expandedEvidence.has(`${record.experiment_id}:${field.field_name}`)"
            class="evidence-list"
          >
            <blockquote v-for="evidence in field.evidence" :key="evidence.evidence_id">
              <div class="evidence-meta">
                <span>第 {{ evidence.page }} 页</span>
                <span>{{ evidenceSource(evidence) }}</span>
                <span v-if="evidence.row_start != null">数据行 {{ evidence.row_start }}</span>
                <span>置信度 {{ formatConfidence(evidence.confidence) }}</span>
                <code>{{ evidence.chunk_id }}</code>
              </div>
              <p>{{ evidence.evidence_text }}</p>
            </blockquote>
          </div>
        </div>
      </div>

      <div v-if="record.unlinked_fields?.length" class="unlinked-fields">
        <strong>未关联候选字段</strong>
        <span v-for="field in record.unlinked_fields" :key="field.field_name">
          {{ fieldLabel(field.field_name) }} · {{ formatFieldValue(field.value) }}
        </span>
      </div>
    </article>
  </section>
</template>
