# ChemExtract Agent

ChemExtract Agent 是一个面向化学论文 PDF 的对话式、OCR-aware Agentic RAG 系统。用户通过自然语言定义抽取字段、筛选条件和证据要求，系统自动完成 PDF/OCR 解析、混合检索、字段抽取、实验记录关联、证据校验、失败恢复与结构化结果导出。当前 OCR 能识别扫描页中的文字与表格文本，但不宣称理解化学结构式或反应示意图。

新 Agent 的 PDF 输入层说明见 [自适应 PDF 解析与 OCR](docs/PDF_INGESTION.md)。

项目的代码分层、服务边界、质量门禁和部署完成标准见
[工程规范与系统边界](docs/ENGINEERING_STANDARDS.md)。

> 当前 Agent 主系统位于 `chemextract/`，原有 `src/` 规则/SciBERT 流水线作为可回归基线保留，两套实现边界独立。

- [目标架构与系统边界](docs/ARCHITECTURE.md)
- [分阶段开发计划与验收标准](docs/DEVELOPMENT_PLAN.md)
- [Pydantic字段、证据与任务协议](docs/SCHEMA_CONTRACTS.md)

## 前端工作区

![ChemExtract Agent 对话工作区](docs/images/chemextract-workspace.png)

工作区采用三栏布局：左侧管理可恢复的历史会话，中间通过对话上传 PDF、定义任务和进行 Human-in-the-loop 确认，右侧展示 PDF/OCR、RAG、Agent 抽取和字段校验的实时执行状态。

## 系统架构

```mermaid
flowchart LR
    U["Vue 对话工作区"] --> A["FastAPI API"]
    A --> M["MySQL 会话与业务数据"]
    A --> Q["Redis 队列、缓存与 Checkpoint"]
    Q --> W["独立 Worker"]
    W --> P["自适应 PDF 解析 / PaddleOCR"]
    P --> R["Chroma Dense + BM25 Hybrid RAG"]
    R --> G["LangGraph + ReAct"]
    G --> D["DeepSeek 任务理解与推理"]
    G --> T["ChemExtract MCP Tools"]
    T --> V["Pydantic 字段与证据校验"]
    V --> L["Catalyst Anchor 记录关联"]
    L --> M
```

FastAPI 只负责请求校验、会话管理、任务创建和结果查询；PDF、OCR、索引和 Agent 推理全部由 Redis 队列后的独立 Worker 执行，避免长任务阻塞 API 进程。

## 技术框架

| 模块 | 技术 | 在项目中的职责 |
| --- | --- | --- |
| 前端 | Vue 3、TypeScript、Vite | 多会话对话工作区、PDF 附件、计划确认、进度与证据展示 |
| API | FastAPI、Pydantic | 版本化接口、输入校验、任务与会话边界 |
| Agent | LangGraph、ReAct、LangChain | 有状态任务编排、工具循环、条件分支、重试与停止条件 |
| 大模型 | DeepSeek | 理解自然语言目标、生成字段计划、选择工具并完成证据约束抽取 |
| 工具协议 | MCP | 封装混合检索、页面/表格上下文、OCR 和证据校验工具 |
| 文档处理 | pdfplumber、Camelot、PaddleOCR | 自适应处理数字型、扫描型和混合型化学论文 |
| RAG | Chroma、Dense Retrieval、BM25 | 建立正文/表格索引并返回带页码、Chunk ID 的 Top-K 证据 |
| 运行时 | Redis Streams | 异步任务队列、短期会话、检索缓存、锁和 Agent Checkpoint |
| 持久化 | MySQL、Alembic | 会话历史、论文、任务、实验记录、字段和证据长期存储 |
| 部署 | Docker Compose、Nginx | 本地多服务编排、前端托管和健康检查 |

## Agent 项目结构

```text
chemextract/
├── agent/            # LangGraph 状态图、ReAct 执行与校验闭环
├── api/              # FastAPI 路由、请求协议和服务边界
├── conversation/     # 意图识别、Skill 路由、长短期会话状态
├── database/         # MySQL ORM、Repository 与持久化模型
├── document/         # PDF 类型检测、原生解析、表格解析和 OCR
├── exporters/        # JSON / Excel 结构化结果导出
├── llm/              # DeepSeek 客户端与结构化输出边界
├── mcp_server/       # ChemExtract MCP Server 与工具注册
├── rag/              # Chunk、BM25、Chroma 与 Hybrid Retrieval
├── runtime/          # Redis Stream、缓存、锁和 Checkpoint
├── schemas/          # Pydantic 任务、字段、证据与 Agent State
└── worker/           # 独立异步任务消费与完整处理流水线
frontend/             # Vue 3 + TypeScript 对话工作区
migrations/           # Alembic 数据库版本迁移
tests/                # API、RAG、数据库、Redis、Agent 与前端测试
docs/                 # 架构、部署、Schema、PDF/OCR 和 Worker 文档
src/                  # 保留的规则/SciBERT 抽取基线
compose.yaml          # MySQL、Redis、Chroma、MCP、API、Worker、前端编排
```

## 对话式 Agent 界面

当前版本提供 Vue 对话工作台，所有用户任务从消息入口进入，PDF 作为会话附件而不是独立表单：

- 无附件时可询问支持字段、扫描型 PDF 处理方式和系统能力；
- 附加 PDF 后可用自然语言描述抽取字段、筛选条件与证据要求；
- DeepSeek 先完成结构化意图识别；能力询问不会误启动任务，抽取要求先形成待确认计划；
- 用户确认计划后才向 Redis 队列提交任务，计划确认点和 Agent 执行状态均可恢复；
- 抽取期间可查询任务状态，完成后可追问字段页码与原文证据并导出结果；
- 对话路由只开放能力说明、实验抽取、状态查询、证据追溯和结果导出等有边界的 Skill；
- DeepSeek 负责理解抽取目标和生成字段计划，LangGraph/ReAct 负责有状态执行，MCP 提供受控工具，Worker 执行 PDF、OCR、RAG 和抽取任务。
- Redis 保存最近 20 轮会话、当前 PDF、计划和任务 Checkpoint；MySQL 持久化完整消息历史与业务结果，刷新页面可恢复会话。
- 左侧历史会话栏从 MySQL 加载标题、最后消息与任务状态；新建会话不会覆盖旧会话，切换后可恢复 PDF、计划、结果和运行进度。

## 催化实验记录契约

- `catalyst` 是最终催化实验记录的必填身份字段；缺少可验证的催化剂证据时，任务进入澄清/复核状态，不生成伪完整记录；
- 表格按单个数据行切块，催化剂证据建立 `table_id + row_start/row_end` 锚点，温度、压力、转化率等字段只能关联到同一行；
- 正文证据使用催化剂所在页作为有界上下文；越界字段进入 `unlinked_fields`，不会静默混入记录；
- 每条 V2 记录保存字段证据、记录级证据、页码、Chunk ID、表格行范围及关联问题，可导出 JSON/Excel 并支持人工复核。

## 运行时间优化

- 已持久化 PDF 复用 MySQL 文档快照，不重复解析/OCR；
- 旧 Chunk Schema 会在下次任务中基于文档快照自动重新切块，无需重新上传 PDF；
- Chroma 中已存在相同 `index_version` 时不重复计算向量；
- 版本化 Hybrid RAG 查询结果写入 Redis TTL 缓存；
- Agent 先串行确定催化剂锚点，再在锚点内并行抽取其余字段，并通过可配置的工具/模型轮次上限终止异常循环。

因此首次处理（冷启动、首次 OCR/Embedding）会慢于同一 PDF 的后续任务；界面进度按解析、索引和字段抽取阶段更新，不再把长时间工作显示为单一的 45%。

本地启动：

```powershell
docker compose up --build -d
```

浏览器访问 `http://127.0.0.1:5173`。FastAPI 接口文档位于
`http://127.0.0.1:8000/docs`，对话入口为 `POST /api/v1/agent/messages`。

## 新 Agent 开发环境

新 `chemextract` 包使用uv管理的独立Python 3.11环境，不依赖旧Conda环境：

```powershell
uv python install 3.11
uv sync
uv run python -m unittest discover -s tests -v
```

`.python-version`固定解释器版本，`uv.lock`锁定完整依赖，`.venv`只保存在本机。
下方Conda说明仅用于运行原有 `src` 基线流水线。

系统同时运行两条文本路线：

- **Baseline**：关键词候选窗口与规则抽取；
- **SciBERT**：在 baseline 基础上使用 SciBERT 语义相似度扩展候选窗口，再进行相同的字段抽取。

旧版基线的表格部分结合 `pdfplumber` 与 Camelot；图片只记录元数据，不识别图片中的实验数值。新 Agent 的扫描页和图片文字识别由 PaddleOCR 路线负责。

## 输出字段

```text
Paper
Catalyst
Loading / g
Temperature / K
Gas Mix
Flow rate / mL min-1
LHSV / h-1
WHSV / h-1
GHSV / h-1
Pressure
Conversion / %
Selectivity / %
```

## 旧版基线结构

```text
src/                            核心抽取、链接、导出和评估代码
CURRENT_PIPELINE_METHODOLOGY.md 当前系统流程与方法说明
ERROR_AUDIT_V18.md              典型错误案例记录
OUTPUTS.md                      输出目录说明
environment.yml                Conda 环境配置
```

论文 PDF、人工整理的 `gs.xlsx`、SciBERT 模型文件和运行输出不包含在仓库中。

## 环境安装

建议使用 Anaconda Prompt：

```powershell
conda env create -f environment.yml
conda activate guerbet-ie
```

Camelot 还需要系统安装 Ghostscript。本项目测试时使用 Ghostscript `10.07.1`。安装后可检查：

```powershell
gswin64c --version
```

## SciBERT 模型

模型权重体积较大，因此不提交到 GitHub。请单独获取 `allenai/scibert_scivocab_uncased`，并放置为：

```text
models/scibert_scivocab_uncased/
```

该目录应包含模型配置、tokenizer 文件和模型权重。也可以通过命令行参数 `--scibert-model-path` 指定其他本地模型目录。

## 运行方法

### 在 VSCode 中运行

1. 将 Python 解释器选择为 `guerbet-ie` 环境；
2. 打开 `src/run_pipeline.py`；
3. 点击运行按钮；
4. 在弹出的文件选择窗口中选择一篇或多篇 PDF。

程序默认启用 Camelot，并依次运行 baseline 与 SciBERT 两条路线。

### 使用命令行运行

处理单篇 PDF：

```powershell
python src/run_pipeline.py --input "path/to/paper.pdf"
```

处理文件夹中的全部 PDF：

```powershell
python src/run_pipeline.py --input "path/to/pdf_folder"
```

只运行指定文本路线：

```powershell
python src/run_pipeline.py --input "path/to/pdf_folder" --text-mode candidate
python src/run_pipeline.py --input "path/to/pdf_folder" --text-mode scibert-similarity
```

`--no-camelot` 仅用于调试或消融实验，正常运行时无需使用。

## 输出位置

默认输出目录为：

```text
outputs/current/
```

批量处理时，最终 Excel 分别为：

```text
outputs/current/baseline/exports/all_results_baseline.xlsx
outputs/current/scibert/exports/all_results_scibert.xlsx
```

中间 JSON 文件保留字段证据、页码、来源类型、局部记录与链接结果，便于追踪错误和人工复核。详细目录见 `OUTPUTS.md`。

## 评估

评估需要本地人工参考表 `gs.xlsx`，该文件不包含在仓库中。完成批量抽取后，在项目根目录运行：

```powershell
python src/evaluate_method_comparison.py --gold gs.xlsx
```

比较报告默认输出为：

```text
outputs/current/evaluation/method_comparison.xlsx
```

报告比较 baseline 与 SciBERT 的行级 recall、precision、预测行数和匹配行数。

## 当前范围

- 已实现：PDF 文本解析、文本字段抽取、双解析器表格抽取、表格式文本回退、证据记录、实验记录链接、Excel 导出和方法比较；
- 尚未实现：曲线图或图片中的 Conversion、Selectivity 等数值识别；
- SciBERT 当前用于语义候选筛选，没有使用人工标注数据进行微调。

本仓库仅包含项目代码和公开说明。论文全文、人工整理数据及其他受许可限制的研究材料应由使用者在本地管理。
