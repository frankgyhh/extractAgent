# Guerbet Catalyst Literature Information Extraction

新 Agent 的 PDF 输入层说明见 [自适应 PDF 解析与 OCR](docs/PDF_INGESTION.md)。

项目的代码分层、服务边界、质量门禁和部署完成标准见
[工程规范与系统边界](docs/ENGINEERING_STANDARDS.md)。

本项目是一个本地运行的科学文献 PDF 信息抽取系统，用于从 Guerbet 反应及相关催化文献的文本和表格中提取催化剂、反应条件与性能数据。

> 当前仓库正在从固定字段抽取流水线演进为 **ChemExtract Agent——多模态化学文献 Agentic RAG 系统**。现有 `src` 流水线作为可回归的规则/SciBERT基线保留，新系统采用独立 `chemextract` 包逐步实现，避免破坏已有能力。

- [目标架构与系统边界](docs/ARCHITECTURE.md)
- [分阶段开发计划与验收标准](docs/DEVELOPMENT_PLAN.md)
- [Pydantic字段、证据与任务协议](docs/SCHEMA_CONTRACTS.md)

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

本地启动：

```powershell
docker compose up --build -d
```

浏览器访问 `http://127.0.0.1:5173`。FastAPI 接口文档位于
`http://127.0.0.1:8000/docs`，对话入口为 `POST /api/v1/agent/messages`。

## 新Agent开发环境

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

表格部分结合 `pdfplumber` 与 Camelot。图片目前只记录元数据，不识别图片中的实验数值。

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

## 项目结构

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
