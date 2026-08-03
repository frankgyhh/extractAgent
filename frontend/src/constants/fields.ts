import type { FieldName } from '@/types/api'

export interface FieldOption {
  name: FieldName
  label: string
  hint: string
}

export interface FieldGroup {
  label: string
  fields: FieldOption[]
}

export const FIELD_GROUPS: FieldGroup[] = [
  {
    label: '实验标识',
    fields: [
      { name: 'experiment_label', label: '实验编号', hint: 'Entry、run 或样品标识' },
      { name: 'reactant', label: '反应物', hint: '起始原料或 feed' },
      { name: 'product', label: '产物', hint: '目标或主要产物' },
    ],
  },
  {
    label: '催化剂',
    fields: [
      { name: 'catalyst', label: '催化剂', hint: '活性相、载体或材料名称' },
      { name: 'catalyst_charge', label: '催化剂用量', hint: '实验实际投料质量' },
      { name: 'metal_loading', label: '金属负载量', hint: '通常为质量百分比' },
    ],
  },
  {
    label: '反应条件',
    fields: [
      { name: 'temperature', label: '温度', hint: '反应温度' },
      { name: 'pressure', label: '压力', hint: '操作或分压' },
      { name: 'reaction_time', label: '反应时间', hint: '时长或停留时间' },
      { name: 'solvent', label: '溶剂', hint: '反应介质' },
      { name: 'gas_composition', label: '气体组成', hint: '进料组成与平衡气' },
      { name: 'flow_rate', label: '流量', hint: '气液相进料速率' },
      { name: 'lhsv', label: 'LHSV', hint: '液时空速' },
      { name: 'ghsv', label: 'GHSV', hint: '气时空速' },
      { name: 'whsv', label: 'WHSV', hint: '质量空速' },
    ],
  },
  {
    label: '性能指标',
    fields: [
      { name: 'yield', label: '收率', hint: '目标产物收率' },
      { name: 'conversion', label: '转化率', hint: '反应物消耗比例' },
      { name: 'selectivity', label: '选择性', hint: '目标产物占比' },
      { name: 'mass_activity', label: '质量活性', hint: '按质量归一化活性' },
      { name: 'ton', label: 'TON', hint: '转化数' },
      { name: 'tof', label: 'TOF', hint: '转化频率' },
    ],
  },
]

export const FIELD_LABELS = Object.fromEntries(
  FIELD_GROUPS.flatMap((group) => group.fields.map((field) => [field.name, field.label])),
) as Record<FieldName, string>

export const DEFAULT_FIELDS: FieldName[] = [
  'catalyst',
  'reactant',
  'product',
  'temperature',
  'pressure',
  'reaction_time',
  'conversion',
  'selectivity',
  'yield',
]
