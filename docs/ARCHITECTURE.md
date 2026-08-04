# ChemExtract Agent 架构设计

## 1. 项目目标

ChemExtract Agent 面向数字型、扫描型和混合型化学论文 PDF。用户上传论文并用自然语言描述需要抽取的字段与筛选条件，系统自主完成任务理解、文档解析、证据检索、字段抽取、结果校验与持久化，最终输出带页码和原文证据的结构化实验记录。

第一版的目标是完成一个可本地部署、可运行、可解释、可评测的单 Agent 系统，而不是追求任意领域、任意字段和复杂多 Agent 协作。

## 2. 第一版范围

### 2.1 必须支持

- 单篇 PDF 上传与自然语言抽取任务。
- 数字型、扫描型、混合型页面的自适应解析。
- 正文和表格的统一建模、差异化切块与字段级来源追踪。
- Chroma Dense 检索与 BM25 关键词检索组成的 Hybrid RAG。
- DeepSeek 任务理解、字段计划生成和 ReAct 工具调用。
- MCP 工具边界与 LangGraph 状态化工作流。
- Pydantic 结构校验和无证据不输出原则。
- MySQL 业务数据持久化，Redis 任务状态、缓存与重复处理锁。
- FastAPI 服务接口、基础 Web 操作页面和 Docker Compose 本地部署。
- JSON、Excel 和页面级原文证据输出。

### 2.2 第一版字段注册表

第一版只允许用户在受支持字段中选择或使用其自然语言别名：

- 实验身份：`experiment_label`、`reactant`、`product`
- 催化剂：`catalyst`、`catalyst_charge`、`metal_loading`
- 反应条件：`solvent`、`reaction_time`、`temperature`、`pressure`、`gas_composition`、`flow_rate`、`lhsv`、`ghsv`、`whsv`
- 反应性能：`yield`、`conversion`、`selectivity`、`mass_activity`、`ton`、`tof`

`catalyst_charge`表示实验实际投加的催化剂质量，`metal_loading`表示催化剂中金属的质量比例，两者不得合并为一个Loading字段。

自然语言筛选条件仅支持上述字段的等值、包含、范围和存在性判断。字段注册表后续可以扩展，但第一版不承诺完全任意字段抽取。

### 2.3 暂不支持

- 曲线图、柱状图等科研图表的数值恢复。
- 分子结构图片到 SMILES 的识别。
- 多 Agent 协同、知识图谱和云原生高可用部署。
- 用户自定义代码执行或不受限制的外部工具调用。
- 无证据的推测性补全。

## 3. 总体流程

```mermaid
flowchart TD
    A["PDF + 自然语言任务"] --> B["FastAPI 创建任务"]
    B --> Q["Redis 任务队列"]
    Q --> W["Worker 执行任务"]
    W --> C["DeepSeek 生成字段计划"]
    C --> D["PDF 原生解析 / PaddleOCR"]
    D --> E["正文与表格统一切块"]
    E --> F["Chroma + BM25 建立索引"]
    F --> G["LangGraph / ReAct Agent"]
    G --> H["MCP 检索与校验工具"]
    H --> I["字段级证据与 Pydantic 校验"]
    I -->|"证据不足且未超预算"| G
    I -->|"完成或达到停止条件"| J["MySQL 持久化"]
    J --> K["JSON / Excel / Web 结果"]
    R["Redis"] -. "任务状态、检索缓存、处理锁" .-> B
    R -. "运行态" .-> G
```

## 4. 组件职责

| 组件 | 唯一主要职责 |
| --- | --- |
| DeepSeek | 理解用户目标、生成字段计划、选择工具、基于证据形成结构化结果 |
| LangChain | 模型消息、Prompt、结构化输出和工具适配 |
| LangGraph | 外层节点编排、状态传递、条件分支、重试预算和停止条件 |
| MCP Server | 向 Agent 暴露边界清晰、参数受控的检索与校验工具 |
| PaddleOCR | 将扫描页面转换为带置信度的文字与版面内容 |
| Chroma | 存储文档向量并执行 Dense 语义检索 |
| BM25 | 对化学式、型号、数值、单位和专业词进行关键词检索 |
| Redis | 保存任务队列、最近会话、计划与Agent Checkpoint、检索缓存和处理锁 |
| MySQL | 持久化会话消息、论文、任务、实验记录、字段、证据和执行轨迹 |
| FastAPI | 提供上传、任务、状态、结果、证据和导出接口 |
| Worker | 消费Redis任务，在HTTP请求生命周期之外执行PDF/OCR、RAG和Agent工作流 |

现有 `src` 中的 PDF 解析、表格解析、规则抽取、记录链接、后处理和导出能力通过适配层复用，并保留为基线与确定性校验工具。

## 5. 核心数据契约

### 5.1 TaskPlan

- `task_id`
- `paper_id`
- `requested_fields`
- `filters`
- `unsupported_fields`
- `needs_clarification`
- `clarification_question`

### 5.2 DocumentBlock / DocumentChunk

- `paper_id`
- `page`
- `block_id` / `chunk_id`
- `content`
- `content_type`: `text`、`table`、`ocr_text`
- `section`
- `table_id`
- `parser`
- `ocr_confidence`
- `metadata`

### 5.3 ExtractedField

- `field_name`
- `raw_value`
- `normalized_value`
- `unit`
- `page`
- `chunk_id`
- `evidence_text`
- `source_type`
- `confidence`
- `status`

所有非空字段必须绑定 `page`、`chunk_id` 和 `evidence_text`。无法建立证据关系时不得输出确定值。

字段值使用可判别联合类型：普通名称使用`TextValue`，数值与单位使用`QuantityValue`，气体组成使用`CompositionValue`，流量使用`FlowValue`。模型输出未定义属性、错误值类型或无证据的`extracted`字段时，Pydantic直接拒绝该结果。

### 5.4 AgentState

- 当前任务与论文标识
- 字段计划
- 文档与索引状态
- 当前处理字段
- 已检索证据
- 已抽取结果
- 工具调用次数
- 重新检索次数
- 错误与最终状态

## 6. Agent 工作流

LangGraph 第一版固定为以下节点：

1. `analyze_task`：把自然语言转换为字段计划。
2. `check_capability`：识别支持、歧义和超范围字段。
3. `ingest_document`：执行页面级解析、OCR 和统一建模。
4. `build_index`：建立 Dense 与 BM25 索引。
5. `react_extract`：逐字段调用 MCP 工具获取证据并抽取。
6. `validate_evidence`：检查证据充分性、单位与来源一致性。
7. `persist_result`：保存最终结果并生成导出文件。

条件分支只保留一个核心闭环：证据不足时重新构造查询或扩展页面上下文；达到次数、工具预算或超时限制后停止并返回可审核状态。

## 7. MCP 工具

最终版本由一个 `ChemExtract MCP Server` 暴露七个高层工具。工具按“文档检查、证据获取、定向补救、结果校验”划分，避免把数据库写入和内部小函数暴露给 Agent。

### `inspect_document`

返回论文页数、章节目录、表格清单、页面解析类型、OCR质量和可检索内容统计。Agent在抽取前使用该工具了解文档结构并确定检索策略。

### `search_evidence`

输入论文标识、字段、查询、元数据过滤条件和Top-K，执行Chroma Dense检索、BM25关键词检索、RRF融合与去重。

### `get_page_context`

根据论文与页码返回当前页或相邻页的正文与块信息，用于补全跨段落、单位和指代关系。

### `get_table_context`

根据论文、表格或Chunk标识返回表题、表头、数据行、脚注及关联页面文本，避免将表格中的数值绑定到错误字段或实验。

### `ocr_page`

对指定的低质量页面执行定向重识别，返回新的OCR文本、置信度和版面块；仅允许在原始解析不足时调用，并受页数与调用预算限制。

### `validate_field`

对候选字段执行值与证据对齐、数值和单位规范化、合理范围、表头关系、论文归属及多证据冲突校验，返回`extracted`、`not_found`、`needs_review`或`extraction_failed`。

### `assess_coverage`

根据用户目标、已检索章节/表格、候选实验区域和当前字段结果评估抽取覆盖情况，返回缺失字段、未覆盖区域和建议的下一轮检索方向，帮助Agent判断继续检索还是结束任务。

所有工具必须强制接收或绑定 `paper_id`，禁止跨论文检索；工具结果只返回必要证据，工具调用具有超时、结果长度和次数限制。

PDF首次解析、索引构建、MySQL持久化、Redis状态更新和结果导出仍由LangGraph确定性节点执行，不暴露为MCP工具。

## 8. RAG 设计

### 8.1 切块

- 正文：优先按章节与段落切分，超长段落再按长度和重叠窗口切分。
- 表格：使用表题、表头和单行或关联行组成自包含 Chunk。
- OCR：保留页码、文本框顺序和 OCR 置信度，低置信结果标记为待复核。
- Chunk ID 基于论文、页码、内容类型和内容摘要稳定生成，便于去重和重建索引。

### 8.2 检索

1. DeepSeek根据字段生成语义查询和精确关键词。
2. Chroma执行Dense召回，BM25执行Sparse召回。
3. 使用RRF合并排名并去重。
4. 使用`paper_id`、页码、章节和内容类型过滤。
5. 返回带来源元数据的Top-K证据。

中文任务与英文论文并存时，任务规划器生成英文检索表达和原始精确术语；Embedding实现通过接口隔离，具体模型在检索阶段用小样本实测后确定。

## 9. 状态与异常语义

任务状态：

- `queued`
- `parsing`
- `indexing`
- `extracting`
- `validating`
- `completed`
- `completed_with_review`
- `needs_clarification`
- `unsupported`
- `failed`

字段状态：

- `extracted`
- `not_found`
- `needs_review`
- `unsupported`
- `extraction_failed`

系统必须区分“论文中没有找到”“用户要求不支持”“文档无法识别”和“证据发生冲突”，不能统一返回空值或失败。

## 10. 数据与缓存

MySQL 第一版表：

- `papers`
- `document_chunks`
- `extraction_tasks`
- `agent_events`
- `experiment_records`
- `extracted_fields`
- `field_evidence`
- `conversation_sessions`
- `conversation_messages`

Redis 第一版键空间：

- `chemextract:tasks`
- `chemextract:progress:{task_id}`
- `chemextract:checkpoint:{task_id}`
- `chemextract:conversation:{session_id}`
- `chemextract:rag:{paper_id}:{request_fingerprint}`
- `chemextract:lock:{task_id}`

Chroma collection 按统一配置管理，所有记录都必须带 `paper_id` 和索引版本。论文内容发生变化时，以内容哈希生成新版本并使旧缓存失效。

## 11. API 与页面

核心接口：

- `POST /api/v1/papers`
- `POST /api/v1/agent/messages`
- `GET /api/v1/agent/sessions`
- `GET /api/v1/agent/sessions/{session_id}`
- `POST /api/v1/tasks`
- `GET /api/v1/tasks/{task_id}`
- `GET /api/v1/tasks/{task_id}/results`
- `GET /api/v1/tasks/{task_id}/exports/{format}`

Vue 对话工作台负责 PDF 附件、计划确认、会话恢复、状态查看、证据展开和结果下载；FastAPI 只提供版本化 API，不执行耗时 PDF/OCR/RAG 任务。

## 12. 部署边界

Docker Compose 最终包含：

- `backend`
- `worker`
- `mcp-server`
- `chroma`
- `redis`
- `mysql`

DeepSeek作为外部API，由本地环境变量提供密钥。`.env`、论文原文、模型权重、数据库卷和运行输出不得提交到Git仓库。

详细的代码依赖、任务事务、安全、可观测性、CI和容器规范见
[`ENGINEERING_STANDARDS.md`](ENGINEERING_STANDARDS.md)。

## 13. 质量要求

- 新代码具有单元测试，核心链路具有集成测试。
- 至少使用一篇数字型PDF和一篇扫描型PDF完成端到端测试。
- DeepSeek和外部服务在测试中可由Fake实现替代，避免单元测试依赖网络。
- Agent工具调用、查询改写、重试和停止原因写入结构化日志。
- 离线评测只使用人工标注的未见论文，不在无Gold Standard时宣称Recall或F1。
- 每个开发阶段结束时更新文档和验收记录。

LangGraph/ReAct 的已实现节点、模型与 MCP 权限边界、停止预算和在线验收结果见
[`AGENT_WORKFLOW.md`](AGENT_WORKFLOW.md)。
