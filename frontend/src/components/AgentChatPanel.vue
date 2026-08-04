<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'

import type { ChatMessage, ConversationPhase } from '@/composables/useAgentConversation'

const props = defineProps<{
  messages: ChatMessage[]
  draft: string
  file: File | null
  phase: ConversationPhase
  canSend: boolean
  sessionId: string
}>()

const emit = defineEmits<{
  draft: [value: string]
  file: [value: File | null]
  send: [value?: string]
}>()

const fileInput = ref<HTMLInputElement | null>(null)
const messageList = ref<HTMLElement | null>(null)
const dragging = ref(false)

watch(
  () => props.messages.length,
  async () => {
    await nextTick()
    messageList.value?.scrollTo({ top: messageList.value.scrollHeight, behavior: 'smooth' })
  },
)

function takeFile(files: FileList | null): void {
  emit('file', files?.item(0) ?? null)
}

function onDrop(event: DragEvent): void {
  dragging.value = false
  takeFile(event.dataTransfer?.files ?? null)
}

function useSuggestion(suggestion: string): void {
  if (suggestion === '选择 PDF') {
    fileInput.value?.click()
    return
  }
  emit('send', suggestion)
}

function formatFileSize(size: number): string {
  return size < 1024 * 1024
    ? `${Math.ceil(size / 1024)} KB`
    : `${(size / 1024 / 1024).toFixed(1)} MB`
}
</script>

<template>
  <section class="chat-panel panel" :class="{ dragging }" @dragover.prevent @drop.prevent="onDrop">
    <header class="chat-heading">
      <div>
        <span class="step-kicker">CONVERSATION-FIRST AGENT</span>
        <h2>化学文献对话工作台</h2>
      </div>
      <span class="session-label">{{ sessionId.slice(0, 20) }}…</span>
    </header>

    <div ref="messageList" class="message-list" aria-live="polite">
      <article
        v-for="message in messages"
        :key="message.id"
        class="chat-message"
        :class="[message.role, { error: message.error }]"
      >
        <div class="message-avatar" aria-hidden="true">
          {{ message.role === 'assistant' ? 'CE' : 'ME' }}
        </div>
        <div class="message-body">
          <div class="message-meta">
            <strong>{{ message.role === 'assistant' ? 'ChemExtract Agent' : '你' }}</strong>
            <span v-if="message.skill">Skill · {{ message.skill }}</span>
          </div>
          <p>{{ message.content }}</p>
          <div v-if="message.attachmentName" class="message-attachment">
            <span>PDF</span>{{ message.attachmentName }}
          </div>
          <div v-if="message.suggestions?.length" class="message-suggestions">
            <button
              v-for="suggestion in message.suggestions"
              :key="suggestion"
              type="button"
              @click="useSuggestion(suggestion)"
            >
              {{ suggestion }}
            </button>
          </div>
        </div>
      </article>

      <article v-if="phase === 'submitting'" class="chat-message assistant typing-message">
        <div class="message-avatar" aria-hidden="true">CE</div>
        <div class="message-body"><span></span><span></span><span></span></div>
      </article>
    </div>

    <div class="chat-composer" :class="{ dragging }">
      <div v-if="file" class="composer-attachment">
        <span class="pdf-badge">PDF</span>
        <span
          ><strong>{{ file.name }}</strong
          ><small>{{ formatFileSize(file.size) }}</small></span
        >
        <button type="button" aria-label="移除附件" @click="emit('file', null)">×</button>
      </div>
      <textarea
        :value="draft"
        rows="3"
        placeholder="输入问题或抽取任务，例如：从附件中提取催化剂、温度和产率，并返回原文证据……"
        @input="emit('draft', ($event.target as HTMLTextAreaElement).value)"
        @keydown.enter.exact.prevent="emit('send')"
      ></textarea>
      <div class="composer-actions">
        <div>
          <button class="attach-button" type="button" @click="fileInput?.click()">
            <span aria-hidden="true">＋</span>附加 PDF
          </button>
          <input
            ref="fileInput"
            class="sr-only"
            type="file"
            accept="application/pdf,.pdf"
            @change="takeFile(($event.target as HTMLInputElement).files)"
          />
          <small>Enter 发送 · Shift + Enter 换行</small>
        </div>
        <button class="send-button" type="button" :disabled="!canSend" @click="emit('send')">
          <span v-if="phase === 'submitting'" class="spinner"></span>
          <span v-else>发送</span>
          <span v-if="phase !== 'submitting'" aria-hidden="true">↑</span>
        </button>
      </div>
    </div>
  </section>
</template>
