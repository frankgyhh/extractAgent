# FastAPI 异步任务服务

## 1. 服务边界

FastAPI 是系统唯一面向 Web 客户端的业务入口，但不执行 PDF 解析、OCR、RAG、MCP 或 DeepSeek 推理。它只负责：

1. 校验并保存 PDF，向 MySQL 注册论文；
2. 将用户请求转换为 `ExtractionTask`，持久化后投递 Redis Stream；
3. 从 Redis 查询实时进度，从 MySQL 查询论文、任务和最终结果；
4. 提供存活与依赖就绪检查。

耗时流程全部由独立 `chemextract-worker` 消费。HTTP 请求返回不等于抽取完成。

## 2. 接口

| 方法 | 路径 | 成功状态 | 作用 |
| --- | --- | --- | --- |
| `GET` | `/health/live` | 200 | 进程存活检查，不访问外部依赖 |
| `GET` | `/health/ready` | 200/503 | 并行检查 MySQL 与 Redis |
| `POST` | `/api/v1/papers` | 201/200 | 上传或复用相同内容的 PDF |
| `GET` | `/api/v1/papers/{paper_id}` | 200 | 查询上传、解析和索引信息 |
| `POST` | `/api/v1/tasks` | 202 | 创建并投递异步抽取任务 |
| `GET` | `/api/v1/tasks/{task_id}` | 200 | 查询阶段、进度和提示信息 |
| `GET` | `/api/v1/tasks/{task_id}/results` | 200 | 读取终态任务的结构化实验记录 |
| `GET` | `/api/v1/tasks/{task_id}/exports/json` | 200 | 下载完整、可追溯的 JSON 结果 |
| `GET` | `/api/v1/tasks/{task_id}/exports/xlsx` | 200 | 下载用于人工复核的 Excel 工作簿 |

Swagger UI 位于 `/docs`，OpenAPI JSON 位于 `/openapi.json`。

## 3. PDF 上传安全与去重

- 接受 `.pdf`，MIME 仅允许 `application/pdf`、`application/octet-stream` 或未声明；
- 校验文件头 `%PDF-`，默认最大 50 MiB；
- 流式读取，不把完整 PDF 加载到 Python 字节数组；
- 使用完整 SHA-256 生成 `paper_id` 与服务端文件名，忽略客户端路径；
- 相同内容重复上传返回 200 和 `deduplicated=true`，复用原论文身份；
- 只有文件完整写入后才登记 MySQL，Worker 不会消费未登记文件。

## 4. 任务幂等

创建任务必须发送 8～128 字符的 `Idempotency-Key` 请求头。服务根据论文身份和该键生成稳定 `task_id`：

```http
POST /api/v1/tasks
Idempotency-Key: 2d5bc760-0377-4a9a-8766-e5d42298b582
Content-Type: application/json

{
  "paper_id": "paper-...",
  "instruction": "提取催化剂、反应温度和产率，并返回页码证据",
  "requested_fields": ["catalyst", "temperature", "yield"],
  "filters": []
}
```

如果 MySQL 已经创建任务但 Redis 暂时不可用，客户端使用同一个键重试时会复用原任务并重新尝试投递。Redis 侧也以 `task_id` 去重，避免一次用户操作产生多个队列消息。同一键不得用于不同请求内容；MySQL 会拒绝身份冲突。

## 5. 状态来源

运行期间以 Redis `TaskProgress` 为准，包含 `status`、`stage`、`percent` 和可选消息；Redis 中没有投影时回退到 MySQL 的持久任务状态。`results` 接口只接受终态任务，运行中的任务返回 409。

终态包括：`completed`、`completed_with_review`、`needs_clarification`、`unsupported` 和 `failed`。

## 6. 导出边界

JSON 与 Excel 在 Worker 中生成，而不是在下载请求中临时计算。处理顺序为：MySQL事务保存实验、字段和证据，生成两个文件，持久化终态，最后ACK Redis消息。任何导出失败都会保留Pending消息供Worker恢复。

JSON保存任务、记录、字段、证据、Schema版本与源数据指纹。Excel包含 `Experiments`、`Fields`、`Evidence` 和 `Metadata` 四个工作表，并对控制字符、超长单元格和公式注入进行处理。API只允许完成或待复核完成的任务下载，响应使用私有且不缓存的策略。

## 7. 本地启动

先启动 MySQL、Redis 并执行 Alembic 迁移，然后分别运行 API 和 Worker：

```powershell
py -m uv run chemextract-api
py -m uv run chemextract-worker
```

可通过环境变量调整监听地址、上传上限和 Vue 开发服务器跨域来源：

```dotenv
API_HOST=0.0.0.0
API_PORT=8000
API_MAX_UPLOAD_BYTES=52428800
CORS_ORIGINS=["http://localhost:5173","http://127.0.0.1:5173"]
```

API、Worker 和 MCP 是三个独立进程。停止 API 不会终止 Worker 已领取的任务；Redis checkpoint 与 MySQL 终态用于恢复和查询。
