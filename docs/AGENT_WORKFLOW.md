# LangGraph 与 DeepSeek ReAct 工作流

## 1. 设计目标

本阶段实现单 PDF、单自然语言任务的 Agent 抽取闭环。DeepSeek 负责理解字段目标和动态选择工具；LangGraph 负责确定性的状态流转、条件分支与停止；MCP Server 负责执行受控的检索、上下文扩展、OCR 和字段校验。

模型不能直接读取文件、操作数据库、执行 Python 或访问任意外部工具。所有论文内容只能通过绑定当前 `paper_id` 和 `index_version` 的 MCP 工具取得。

## 2. 工作流

```mermaid
flowchart TD
    A["ExtractionTask"] --> B["analyze_task"]
    B -->|"需要澄清/不支持/失败"| Z["终止并记录原因"]
    B -->|"字段计划有效"| C["extract_field"]
    C --> D["DeepSeek ReAct"]
    D --> E["MCP 文档检查与证据检索"]
    E --> F["MCP 页面/表格扩展或定向 OCR"]
    F --> G["MCP validate_field"]
    G -->|"证据或格式不合法"| D
    G -->|"服务端校验通过"| H["submit_field"]
    H --> I{"还有字段？"}
    I -->|"是"| C
    I -->|"否"| J["MCP assess_coverage"]
    J --> K["completed / completed_with_review"]
```

## 3. ReAct 硬约束

- Agent 只允许使用六个字段处理工具：`inspect_document`、`search_evidence`、`get_page_context`、`get_table_context`、`ocr_page`、`validate_field`。
- `assess_coverage` 由 LangGraph 的确定性节点调用，模型不能用它跳过字段抽取。
- 模型提供的 `paper_id` 必须与任务一致；获得索引版本后，模型不能自行切换版本。
- 提交 `extracted` 前必须成功执行 `inspect_document`，且提交内容必须与某次成功的 `validate_field.validated_field` 完全一致。
- 提交 `not_found` 前默认至少执行两次不同的证据检索。
- 每个字段默认最多 8 次 MCP 调用和 12 次模型决策。达到预算后返回 `extraction_failed`，不会无限循环。
- 运行轨迹只记录工具、状态、计数和停止原因，不保存模型私有思维链。

## 4. LangGraph 状态

`AgentState` 保存任务、字段计划、索引版本、当前字段、字段结果、工具调用数、检索轮次、状态、停止原因和审计事件。条件边只根据这些结构化状态路由。

主要终止状态：

- `completed`：所有要求字段均通过证据校验和覆盖检查。
- `completed_with_review`：存在缺失、低置信度、冲突或不支持字段。
- `needs_clarification`：用户要求存在影响执行的歧义。
- `unsupported`：没有可处理字段。
- `failed`：规划、工具或覆盖检查发生不可恢复错误。

## 5. 当前验收结果

- 离线 Fake 模型验证了成功抽取、跨论文拒绝、过早 `not_found` 拒绝和预算终止。
- MCP 内存协议验证了真实工具发现与调用，不绕过 MCP 业务边界。
- DeepSeek 在线 Smoke Test 自主执行 2 轮检索和 6 次 MCP 调用；两次不符合校验结果的提交被拒绝后，模型修正并成功提交带 2 条证据的 `conversion`。

当前 MCP 会话和论文状态仍在同一开发进程中组合。阶段 8 接入 MySQL 与 Redis 后，文档元数据、任务状态和正式结果将可跨 Worker/MCP 进程共享。
