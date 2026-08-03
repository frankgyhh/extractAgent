import { FIELD_LABELS } from '@/constants/fields'
import type { Evidence, FieldName, FieldValue, TaskStatus } from '@/types/api'

export const STATUS_LABELS: Record<TaskStatus, string> = {
  queued: '等待执行',
  parsing: '解析 PDF / OCR',
  indexing: '构建 Hybrid RAG 索引',
  extracting: 'Agent 检索与抽取',
  validating: '证据与字段校验',
  completed: '抽取完成',
  completed_with_review: '完成，部分字段待复核',
  needs_clarification: '需要补充要求',
  unsupported: '任务暂不支持',
  failed: '执行失败',
}

export function fieldLabel(fieldName: FieldName): string {
  return FIELD_LABELS[fieldName]
}

export function formatConfidence(confidence: number | null): string {
  return confidence === null ? '—' : `${Math.round(confidence * 100)}%`
}

export function formatFieldValue(value: FieldValue | null): string {
  if (!value) return '未找到'
  if (value.kind === 'composition') {
    return value.components
      .map((component) => {
        if (component.is_balance) return `${component.name}（balance）`
        const numeric = component.value === null ? '' : ` ${component.value}`
        return `${component.name}${numeric}${component.unit ?? ''}`
      })
      .join(' / ')
  }
  if (value.kind === 'quantity') {
    if (value.normalized_value !== null) {
      return `${value.normalized_value} ${value.normalized_unit ?? ''}`.trim()
    }
  }
  if (value.kind === 'flow' && value.value !== null) {
    return `${value.value} ${value.unit ?? ''}`.trim()
  }
  if (value.kind === 'text' && value.normalized_value) return value.normalized_value
  return value.raw_value
}

export function evidenceSource(evidence: Evidence): string {
  const labels: Record<Evidence['source_type'], string> = {
    text: '正文',
    table: '表格',
    table_like_text: '类表格文本',
    ocr_text: 'OCR',
  }
  return labels[evidence.source_type]
}
