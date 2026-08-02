# ChemExtract 工程规范与系统边界

## 1. 工程目标

本项目的完成标准不是“在开发机上运行一次”，而是：新环境可复现安装、模块职责可解释、接口有契约、任务失败可恢复、服务可观测、部署可验证、简历描述可由代码和测试证明。

本文是后续开发的硬性验收标准。若功能通过但违反边界、缺少测试或无法部署，该阶段仍视为未完成。

## 2. 代码分层与依赖方向

```text
api / mcp_server / worker / cli       入口与传输层
                ↓
services / agent                      应用编排与用例层
                ↓
document / rag / llm / database       基础设施适配层
                ↓
schemas / core                        稳定契约与公共基础层
```

依赖只能自上而下：

- `schemas`：Pydantic数据契约、枚举和字段注册表；不得导入数据库、LLM、RAG、API或MCP。
- `core`：配置、日志、异常和路径；不得包含具体业务流程。
- `document`：PDF/OCR解析；只输出统一文档契约，不访问Chroma、Redis、MySQL或DeepSeek。
- `rag`：切块、Chroma适配、BM25索引和检索；不得理解HTTP请求、写MySQL或直接调用DeepSeek。
- `llm`：DeepSeek客户端、Prompt和结构化输出适配；不得直接写数据库。
- `database`：MySQL正式持久化与Redis运行态Repository实现；不得承载向量检索或Agent决策。
- `services`：组合端口接口完成用例，负责事务和幂等边界。
- `agent`：LangGraph状态机、节点和停止条件；通过接口调用服务或MCP，不直接拼接SQL。
- `mcp_server`：工具协议、参数校验和结果裁剪；不负责首次解析、建索引和最终持久化。
- `api`：HTTP参数、安全校验和响应映射；不得在请求线程内执行完整抽取。
- `legacy`：旧`src`流水线的唯一适配入口；新模块禁止直接导入`src`。

跨层交互优先依赖 `Protocol`/抽象接口和Pydantic契约，基础设施实现由应用启动时注入。

## 3. 运行时服务边界

| 服务 | 职责 | 明确禁止 |
| --- | --- | --- |
| `backend` | 上传、认证预留、任务创建、状态/结果查询、静态页面 | 同步执行OCR或Agent长任务 |
| `worker` | 消费任务、运行LangGraph、处理重试和持久化 | 对公网暴露端口 |
| `mcp-server` | 暴露七个受控检索/校验工具 | 任意文件访问、任务持久化、无限结果 |
| `chroma` | Dense向量与元数据过滤 | 保存正式业务记录 |
| `redis` | 队列、运行状态、缓存、分布式锁 | 作为最终结果数据库 |
| `mysql` | 论文、任务、实验、字段、证据的正式记录 | 保存PDF文件和模型权重 |

只有 `backend` 对宿主机开放业务端口。其余服务位于Compose内部网络；DeepSeek是经环境变量配置的外部依赖。

## 4. API、MCP与数据契约

- API和MCP输入必须使用Pydantic校验，未知字段默认拒绝。
- 外部接口必须有稳定状态码、错误码、错误消息和 `request_id`/`task_id`。
- 数据库实体、API响应与Agent状态不得共用可随意扩展的字典。
- 所有非空抽取字段必须绑定 `paper_id`、页码、Chunk ID和原文证据。
- MCP工具强制绑定 `paper_id`，限制Top-K、页码范围、响应长度、超时和调用次数。
- 契约发生不兼容变更时更新API版本、索引版本或迁移脚本，不静默覆盖旧数据。

## 5. 任务、事务与幂等性

- FastAPI创建任务后立即返回 `202 + task_id`，worker异步执行。
- 任务状态变化必须符合状态机，不允许从终态回到运行态。
- 论文使用内容哈希标识版本；相同文件重复上传应复用解析/索引或明确创建新任务。
- Redis锁只保护并发过程，MySQL唯一约束保证最终幂等。
- 正式结果写入使用数据库事务：实验、字段和证据要么一起成功，要么一起回滚。
- 重试只用于明确的暂时性错误；参数错误、超范围任务和证据不足不得盲目重试。

## 6. 配置与安全边界

- 配置统一来自 `Settings`，代码中不读取散落的环境变量。
- `.env`、API Key、论文原文、模型权重、运行输出和数据库卷禁止提交。
- 上传文件校验扩展名、MIME、文件头、大小和页数，并使用服务生成的文件名，防止路径穿越。
- 日志不得记录API Key、完整用户文件或超长论文原文。
- Agent只能调用注册的MCP工具；不提供Shell、任意代码执行和任意URL访问。
- 所有外部调用设置连接超时、读取超时、最大重试和并发限制。

## 7. 日志与可观测性

统一使用结构化日志，至少包含：

- `timestamp`、`level`、`service`、`environment`；
- `request_id`、`task_id`、`paper_id`、`agent_run_id`；
- 当前阶段/节点、耗时、重试次数、工具名和停止原因；
- 异常类型与可定位消息，不记录密钥。

服务提供 `/health/live` 和 `/health/ready`。就绪检查应验证必要依赖，而存活检查不得依赖外部DeepSeek API。

## 8. 测试与质量门禁

测试分四层：

1. 单元测试：无网络、无真实数据库，使用Fake端口实现。
2. 契约测试：Pydantic、API、MCP和状态机的合法/非法输入。
3. 集成测试：真实Chroma、Redis、MySQL、PaddleOCR或DeepSeek，显式启用。
4. 端到端测试：从上传PDF到查询/导出结果，在Docker Compose环境执行。

每次提交的本地与CI门禁：

```powershell
python -m uv run --group dev ruff format --check chemextract tests
python -m uv run --group dev ruff check chemextract tests
python -m uv run --group dev mypy chemextract
python -m uv run --group dev pytest --cov=chemextract --cov-report=term-missing
```

新增代码必须有类型标注和测试；覆盖率初始门槛为70%，随着核心链路完成提高到80%。不得通过大范围 `noqa`、`type: ignore` 或降低门槛掩盖问题。

## 9. Docker与部署标准

- 镜像使用固定基础版本，分层安装依赖，并以非root用户运行。
- Backend、Worker和MCP共用同一代码镜像、使用不同启动命令，避免三份环境漂移。
- 容器包含健康检查、优雅退出、日志输出到stdout/stderr和合理资源限制。
- MySQL、Redis和Chroma使用命名卷；应用容器保持无状态。
- 数据库迁移作为显式启动步骤执行，不在每个请求中自动建表。
- Compose使用依赖健康条件而不是只依赖启动顺序。
- `.env.example`只提供变量名和安全默认值；生产密钥通过外部环境注入。

## 10. 阶段完成定义（Definition of Done）

每个开发阶段必须同时满足：

- 功能与异常路径已实现；
- 数据/模块边界没有被绕过；
- 单元或集成测试通过；
- Ruff、Mypy和覆盖率门禁通过；
- 配置、日志和错误语义已补齐；
- 真实样例完成一次可重复验证；
- README/对应设计文档已更新；
- 简历表述没有超出实际实现。
