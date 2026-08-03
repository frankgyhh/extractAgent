<script setup lang="ts">
import type { HealthResponse } from '@/types/api'

defineProps<{
  health: HealthResponse | null
  checking: boolean
}>()
</script>

<template>
  <header class="system-header">
    <div class="brand-lockup">
      <div class="brand-mark" aria-hidden="true"><span></span><span></span><span></span></div>
      <div>
        <p class="eyebrow">CHEMICAL LITERATURE INTELLIGENCE</p>
        <h1>ChemExtract <span>Agent</span></h1>
      </div>
    </div>

    <div class="health-chip" :class="{ healthy: health?.status === 'ok' }">
      <span class="health-dot"></span>
      <span v-if="checking">检查服务中</span>
      <span v-else-if="health?.status === 'ok'">系统就绪</span>
      <span v-else>服务未就绪</span>
    </div>
  </header>
</template>
