# ChemExtract 数据契约说明

## 目的

Pydantic模型是DeepSeek、LangGraph、MCP、RAG、API和MySQL之间的统一数据语言。模型默认拒绝未声明字段，避免LLM输出看似合理但系统无法解释的数据。

## 字段值类型

| 类型 | 适用字段 | 关键内容 |
| --- | --- | --- |
| `TextValue` | catalyst、reactant、product、solvent、experiment_label | 原始文本与规范文本 |
| `QuantityValue` | temperature、pressure、charge、loading、space velocity、performance | 原始值、数值、单位、规范值与规范单位 |
| `CompositionValue` | gas_composition | 气体组分、比例、比例单位与balance标志 |
| `FlowValue` | flow_rate | 数值、单位、气液相、组分与标准状态 |

## 证据约束

`ExtractedField`的状态决定允许的数据：

- `extracted`：必须同时包含合法值和至少一条Evidence。
- `not_found`：不得包含候选值，表示论文中未找到。
- `unsupported`：不得包含候选值，表示系统不支持该字段。
- `needs_review`：允许保留候选值和冲突证据，由用户审核。
- `extraction_failed`：不得包含候选值，表示文档或工具执行失败。

每条Evidence必须包含`paper_id`、`chunk_id`、页码、来源类型和原文。ExperimentRecord会拒绝属于其他论文的证据。

## 示例

```json
{
  "field_name": "temperature",
  "value": {
    "kind": "quantity",
    "raw_value": "180 °C",
    "value": 180,
    "unit": "°C",
    "normalized_value": 453.15,
    "normalized_unit": "K"
  },
  "status": "extracted",
  "evidence": [
    {
      "evidence_id": "ev-001",
      "paper_id": "paper-001",
      "chunk_id": "chunk-023",
      "page": 6,
      "source_type": "text",
      "evidence_text": "The reaction was conducted at 180 °C."
    }
  ]
}
```

## 任务协议

用户原始要求保存为`ExtractionTask`。DeepSeek后续把它转换为`TaskPlan`，其中每个`FieldPlan`保存规范字段名、语义查询、精确关键词和优先证据类型。

不支持的用户字段进入`unsupported_fields`；有歧义时必须设置`needs_clarification=true`并给出`clarification_question`，不得静默猜测用户意图。

## 旧流水线适配

`chemextract.legacy.adapt_legacy_field_evidence`将现有`src`输出的字段名、值、页码和证据转换为新模型。旧值只做安全的类型包装，真正的单位换算和领域校验留给后续`validate_field`工具完成。
