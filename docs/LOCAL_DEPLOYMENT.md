# ChemExtract Agent 本地容器部署

## 1. 部署目标

Docker Compose 将项目划分为七个职责独立的服务：

| 服务 | 作用 | 是否暴露给宿主机 |
| --- | --- | --- |
| `frontend` | Vue 静态页面与 Nginx 反向代理 | `5173` |
| `api` | 上传、创建任务、查询状态和下载结果 | `8000` |
| `worker` | 执行 PDF/OCR、索引、LangGraph 和 Agent 流程 | 否 |
| `mcp-server` | 暴露七个受约束的化学文献工具 | 否 |
| `mysql` | 持久化论文、任务、实验、字段和证据 | 否 |
| `redis` | 任务队列、进度、缓存、锁和恢复状态 | 否 |
| `chroma` | 持久化 Dense 向量索引 | 否 |

`migrate` 是一次性初始化任务：MySQL 健康后执行 Alembic，迁移成功后 API、MCP 和
Worker 才会启动。它正常退出不代表故障。

Worker 对 Redis Stream 的单次阻塞读取为 1 秒；`REDIS_SOCKET_TIMEOUT_SECONDS`
默认设为 15 秒，必须保持大于该阻塞窗口，避免把正常的空队列误判为连接超时。

## 2. 首次配置

项目根目录必须存在 `.env`。真实密钥只能放在该文件中，不能写入 Dockerfile、
`compose.yaml` 或提交到 Git。

至少确认以下配置：

```dotenv
DEEPSEEK_API_KEY=你的真实密钥
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-v4-flash
MYSQL_PASSWORD=请替换为本地数据库密码
MYSQL_ROOT_PASSWORD=请替换为本地root密码
```

若 MySQL 密码留空，Compose 会使用仅用于本地开发的非空默认值。为了理解真实部署流程，
建议显式设置密码。

## 3. 构建和启动

在 `D:\job\extractAgent` 执行：

```powershell
docker compose config --quiet
docker compose up --build -d
docker compose ps
```

首次构建 Worker/MCP 会安装 PaddleOCR，并在第一次处理文献时下载 OCR 与 embedding
模型，耗时和磁盘占用都明显高于后续启动。

启动完成后：

- Web 工作台：`http://127.0.0.1:5173`
- FastAPI 文档：`http://127.0.0.1:8000/docs`
- API 就绪检查：`http://127.0.0.1:8000/health/ready`

MySQL、Redis、Chroma 和 MCP 仅在 Compose 内部网络中开放，浏览器不直接访问它们。

## 4. 观察与排障

查看整体状态：

```powershell
docker compose ps
```

持续查看 API、Worker 和 MCP 日志：

```powershell
docker compose logs -f api worker mcp-server
```

单独查看数据库迁移：

```powershell
docker compose logs migrate
```

任务请求的同步边界是：

```text
Browser -> Nginx -> FastAPI -> MySQL + Redis Stream
                                  |
                                  v
                              Worker
                       PDF/OCR -> Chroma
                                  |
                                  v
                         DeepSeek -> MCP
```

API 不在请求进程中执行 PDF、OCR、RAG 或 Agent；浏览器轮询任务状态，Worker 完成后
由 API 从 MySQL 返回结构化结果，并从共享数据卷下载 JSON/Excel。

## 5. 停止与数据生命周期

停止服务但保留数据：

```powershell
docker compose down
```

再次执行 `docker compose up -d` 会复用 MySQL、Redis、Chroma、应用数据与模型缓存卷。

以下命令会永久删除数据库、向量索引、上传论文、导出结果和模型缓存，只能在明确需要
从零初始化时使用：

```powershell
docker compose down --volumes
```

## 6. 部署边界

- `.env`、论文 PDF、数据库卷和模型缓存不进入 Git。
- API 与 Worker 是不同进程；API 重启不会中断已入队任务的持久化记录。
- MySQL 是正式业务数据源，Redis 不是最终结果数据库。
- Chroma 只保存 Dense 索引；BM25 从 MySQL 中的版本化 chunks 在 MCP 进程内惰性重建。
- Worker 和 MCP 使用相同 Chroma 服务与模型缓存，避免容器间索引和 embedding 不一致。
- Nginx 只代理 `/api` 与 `/health`，不会把 MySQL、Redis、Chroma 或 MCP 暴露给浏览器。
