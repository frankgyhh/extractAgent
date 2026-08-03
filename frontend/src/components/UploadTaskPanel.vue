<script setup lang="ts">
import { ref } from 'vue'

import { FIELD_GROUPS } from '@/constants/fields'
import type { FieldName } from '@/types/api'
import type { WorkflowPhase } from '@/composables/useExtractionTask'

const props = defineProps<{
  file: File | null
  instruction: string
  selectedFields: FieldName[]
  phase: WorkflowPhase
  canSubmit: boolean
}>()

const emit = defineEmits<{
  file: [value: File | null]
  instruction: [value: string]
  toggleField: [value: FieldName]
  submit: []
  reset: []
}>()

const fileInput = ref<HTMLInputElement | null>(null)
const dragging = ref(false)

function openPicker(): void {
  if (props.phase !== 'submitting' && props.phase !== 'running') fileInput.value?.click()
}

function takeFile(files: FileList | null): void {
  emit('file', files?.item(0) ?? null)
}

function onDrop(event: DragEvent): void {
  dragging.value = false
  takeFile(event.dataTransfer?.files ?? null)
}

function formatFileSize(size: number): string {
  return size < 1024 * 1024
    ? `${Math.ceil(size / 1024)} KB`
    : `${(size / 1024 / 1024).toFixed(1)} MB`
}
</script>

<template>
  <section class="task-card panel">
    <div class="section-heading">
      <div>
        <span class="step-kicker">01 · DEFINE EXTRACTION</span>
        <h2>上传文献并定义目标</h2>
      </div>
      <button v-if="file" class="text-button" type="button" @click="emit('reset')">重新开始</button>
    </div>

    <button
      class="upload-zone"
      :class="{ dragging, selected: file }"
      type="button"
      @click="openPicker"
      @dragenter.prevent="dragging = true"
      @dragover.prevent
      @dragleave.prevent="dragging = false"
      @drop.prevent="onDrop"
    >
      <input
        ref="fileInput"
        class="sr-only"
        type="file"
        accept="application/pdf,.pdf"
        @change="takeFile(($event.target as HTMLInputElement).files)"
      />
      <span class="upload-icon" aria-hidden="true">PDF</span>
      <span v-if="file" class="upload-copy">
        <strong>{{ file.name }}</strong>
        <small>{{ formatFileSize(file.size) }} · 点击可替换</small>
      </span>
      <span v-else class="upload-copy">
        <strong>拖拽化学论文 PDF 到这里</strong>
        <small>或点击选择文件 · 支持数字型、扫描型与混合型 PDF · 最大 50 MiB</small>
      </span>
    </button>

    <label class="form-field">
      <span class="field-label">抽取任务</span>
      <textarea
        :value="instruction"
        rows="4"
        placeholder="例如：提取所有催化实验的反应条件、转化率和选择性，并保留原文证据。"
        @input="emit('instruction', ($event.target as HTMLTextAreaElement).value)"
      ></textarea>
      <small>DeepSeek 会理解该要求、制定检索计划，并决定何时调用 MCP 工具。</small>
    </label>

    <div class="field-selector">
      <div class="field-selector-title">
        <span class="field-label">目标字段</span>
        <small>已选择 {{ selectedFields.length }} 项</small>
      </div>
      <div v-for="group in FIELD_GROUPS" :key="group.label" class="field-group">
        <p>{{ group.label }}</p>
        <div class="field-chips">
          <button
            v-for="field in group.fields"
            :key="field.name"
            class="field-chip"
            :class="{ active: selectedFields.includes(field.name) }"
            :title="field.hint"
            type="button"
            @click="emit('toggleField', field.name)"
          >
            <span class="check-mark">{{ selectedFields.includes(field.name) ? '✓' : '+' }}</span>
            {{ field.label }}
          </button>
        </div>
      </div>
    </div>

    <button class="primary-button" type="button" :disabled="!canSubmit" @click="emit('submit')">
      <span v-if="phase === 'submitting'" class="spinner"></span>
      {{ phase === 'submitting' ? '正在上传与创建任务' : '启动 Agent 抽取' }}
      <span v-if="phase !== 'submitting'" aria-hidden="true">→</span>
    </button>
  </section>
</template>
