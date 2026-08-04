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

每条Evidence必须包含`paper_id`、`chunk_id`、页码、来源类型和原文。表格证据由 MCP 校验层根据索引中的 Chunk 元数据补充可信的`table_id`、`row_start`和`row_end`，不接受模型伪造行范围。ExperimentRecord会拒绝属于其他论文的证据。

## 催化实验记录 V2

`catalyst`是催化实验记录的强制身份字段。V2 记录必须包含一个已抽取且有证据的催化剂，并由该证据建立`ExperimentAnchor`：

- 表格来源：锚点为`table_id + row_start/row_end`，其他字段必须来自同一行范围；
- 正文/OCR来源：锚点为催化剂证据所在页，其他字段必须处于该页面边界；
- 无法证明与锚点属于同一实验的候选字段进入`unlinked_fields`并触发`needs_review`；
- `record_evidence`保存去重后的整条记录证据，`relationship_issues`解释关联失败原因。

当前版本每个任务生成一条有证据锚点的实验记录；多催化剂、多实验批量分段属于后续扩展，不能把不同表格行静默拼成一条记录。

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
