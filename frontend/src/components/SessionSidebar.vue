<script setup lang="ts">
import type { ConversationSessionSummary, ConversationStage } from '@/types/api'

defineProps<{
  sessions: ConversationSessionSummary[]
  currentSessionId: string
  loading: boolean
}>()

const emit = defineEmits<{
  newSession: []
  selectSession: [sessionId: string]
}>()

const STAGE_LABELS: Record<ConversationStage, string> = {
  idle: '未开始',
  awaiting_confirmation: '待确认',
  running: '执行中',
  retryable_failed: '可恢复',
  completed: '已完成',
  needs_review: '待复核',
}

function formatUpdatedAt(value: string): string {
  const date = new Date(value)
  const now = new Date()
  if (date.toDateString() === now.toDateString()) {
    return new Intl.DateTimeFormat('zh-CN', {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(date)
  }
  return new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit' }).format(date)
}
</script>

<template>
  <aside class="agent-sidebar panel" aria-label="历史会话">
    <div class="sidebar-heading">
      <div>
        <span>WORKSPACE</span>
        <strong>历史会话</strong>
      </div>
      <span class="session-count">{{ sessions.length }}</span>
    </div>

    <button class="new-session-button" type="button" @click="emit('newSession')">
      <span>＋</span> 新建会话
    </button>

    <div class="session-list" aria-live="polite">
      <p v-if="loading" class="session-list-empty">正在加载会话…</p>
      <p v-else-if="sessions.length === 0" class="session-list-empty">
        暂无历史会话。发送第一条消息后，会话会长期保存在这里。
      </p>
      <template v-else>
        <button
          v-for="session in sessions"
          :key="session.session_id"
          class="session-item"
          :class="{ active: session.session_id === currentSessionId }"
          type="button"
          @click="emit('selectSession', session.session_id)"
        >
          <span class="session-item-topline">
            <strong>{{ session.title }}</strong>
            <time :datetime="session.updated_at">{{ formatUpdatedAt(session.updated_at) }}</time>
          </span>
          <span class="session-preview">{{ session.last_message || '等待第一条消息' }}</span>
          <span class="session-state" :data-stage="session.stage">
            <i></i>{{ STAGE_LABELS[session.stage] }}
          </span>
        </button>
      </template>
    </div>

    <div class="sidebar-memory-note">
      <span>MEMORY</span>
      <p>Redis 保存运行态与短期上下文，MySQL 持久化完整会话和抽取计划。</p>
    </div>
  </aside>
</template>
