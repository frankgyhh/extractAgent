# 自适应 PDF 解析与 OCR

## 目标

文档输入层逐页判断 PDF 内容质量，并将数字正文、表格和 OCR 文本统一转换为 `DocumentBlock`。后续切块、RAG 和 Agent 只依赖统一契约，不直接依赖 pdfplumber、Camelot 或 PaddleOCR 的原始返回格式。

## 页面路由

| 页面类型 | 判断依据 | 处理方式 |
| --- | --- | --- |
| `digital` | 原生文本层达到字符数和可打印字符阈值 | pdfplumber 正文解析；pdfplumber + Camelot 表格解析 |
| `scanned` | 原生文本很少，页面主要由大幅栅格图像构成 | PDFium 以 200 DPI 渲染；PaddleOCR PP-OCRv5 mobile 识别 |
| `mixed` | 存在部分原生文本，但不足以作为可靠文本层 | 保留原生内容，并对整页补充 OCR |
| `unreadable` | 既没有可靠文本，也未检测到足够的页面图像 | 返回明确状态；不伪造文本 |

可靠原生文本优先，因此包含普通论文插图的数字页不会被重复 OCR。每页报告会保存字符数、图片覆盖比例、路由原因、是否需要 OCR 和是否实际执行 OCR。

## 可追溯输出

每个内容块至少包含：

- `paper_id`、`page` 和稳定的 `block_id`；
- `source_type`：`text`、`table` 或 `ocr_text`；
- `parser`：pdfplumber、Camelot flavor 或 PaddleOCR；
- 表格块的 `table_id`、`row_index`；
- OCR 块的页面坐标与识别置信度。

Camelot Stream 会将双栏论文正文误识别为两列表格。当前实现使用行列数、解析准确度、空白比例和平均单元格长度过滤这类伪表格。

## 本地安装与运行

基础解析环境：

```powershell
python -m uv sync
```

包含 PaddleOCR CPU 运行时：

```powershell
python -m uv sync --extra ocr
```

检查数字论文并导出 JSON：

```powershell
python -m uv run chemextract-parse "inputs/incoming/Hanspal 2017.pdf" `
  --output "outputs/parsed/hanspal.json"
```

处理扫描件：

```powershell
python -m uv run chemextract-parse "path/to/scanned.pdf" --ocr `
  --output "outputs/parsed/scanned.json"
```

PaddleOCR 首次运行会下载 PP-OCRv5 mobile 检测和识别模型，后续运行复用本地缓存。

## 当前验证结果

- 29 个常规单元测试通过，真实 PaddleOCR 集成测试默认跳过，需显式启用；
- `Hanspal 2017.pdf`：9 页均判为数字页，产生 9 个正文块和 4 个表格的 78 个表格行块；
- 合成图像型 PDF：成功路由至 PaddleOCR，并识别关键数值 `453`；
- 仓库中的 11 篇论文均具有文本层，因此最终 OCR 泛化评估仍需要一篇真实扫描型化学论文。

真实 OCR 集成测试：

```powershell
$env:CHEMEXTRACT_RUN_OCR_INTEGRATION="1"
python -m uv run python -m unittest tests.test_paddle_ocr_integration -v
```

PaddleOCR 3.x 的 `predict()` 和结果字段依据其官方文档实现：
[General OCR Pipeline](https://www.paddleocr.ai/v3.3.1/en/version3.x/pipeline_usage/OCR.html)。
