---
name: md-pdf-convert
description: Markdown 与 PDF 双向转换。把 Markdown(GFM) 排版成 A4 中文 PDF（pandoc + Edge 无头打印），或把文本型 PDF 还原成 Markdown（标题/段落/列表/表格/代码/链接/图片）。当用户需要「把 md 转 pdf」「把 pdf 转 md / 提取文档为 markdown」或验证往返一致性时使用。
---

# Markdown ⇄ PDF 双向转换

## 适用场景

- 给 Markdown 文档生成分页版 PDF（设计文档、评审单、会议纪要）
- 把文本型 PDF（导出的 Word / 浏览器打印 / LaTeX）还原成可编辑 Markdown
- 需要验证 md → pdf → md 往返内容一致

## 已验证工具链（本机）

| 工具 | 路径/版本 | 用途 |
|---|---|---|
| pandoc | `C:\Program Files\Pandoc\pandoc.exe` 3.10 | md → HTML5（GFM 解析、`--embed-resources` 内嵌图片/CSS） |
| Edge（或 Chrome）headless | `C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe` | HTML → PDF（`--headless=new --print-to-pdf --no-pdf-header-footer`） |
| Python 3.12 + PyMuPDF | `pymupdf` 1.28（`pypdf` 也装了） | PDF 解析（PDF → md，以及校验页数） |
| MiKTeX `pdfinfo` / `pdftotext` | 可选 | 快速核对页数/文本 |

探测命令（换机器先跑）：

```powershell
pandoc --version | Select-Object -First 1
Test-Path 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
python -c "import pymupdf; print(pymupdf.__doc__.splitlines()[0])"
```

## 目录结构

```
.github/skills/md-pdf-convert/
├── SKILL.md
└── scripts/
    ├── md2pdf.py   # Markdown → PDF
    └── pdf2md.py   # PDF → Markdown
```

## 方向一：Markdown → PDF

```powershell
python .github\skills\md-pdf-convert\scripts\md2pdf.py 'D:\Real_Project\九洲\NewGameplay_Review.md'
# 指定输出 / 标题 / 自定义样式：
python .github\skills\md-pdf-convert\scripts\md2pdf.py doc.md -o out\doc.pdf --title '文档标题' --css style.css
```

| 参数 | 说明 |
|---|---|
| `input` | 输入 `.md` |
| `-o/--output` | 输出 `.pdf`，默认与输入同名同目录 |
| `--title` | 文档无 H1 时渲染标题块；有 H1 时只写 PDF 元数据标题（避免标题重复） |
| `--css` | 替换内置样式（默认见脚本 `DEFAULT_CSS`：A4、边距 18/16mm、微软雅黑 11pt、行高 1.65） |
| `--reveal` | 保留中间产物在 `<输出名>.build/`（html、css、browser-profile），默认用临时目录并自动清理 |
| `--pandoc` / `--browser` | 显式指定可执行文件；浏览器也可用环境变量 `MD2PDF_BROWSER` |

要点：

- 流程：`pandoc -f gfm -t html5 -s --embed-resources --css ...`（工作目录=md 所在目录，保证相对路径图片可内嵌）→ Edge `--headless=new --no-pdf-header-footer --print-to-pdf`。
- 无页眉页脚、无页码（Chromium 不支持 CSS `@bottom-center`）；A4 约 11pt 正文。
- 目录有 GFM 表格、`blockquote`、代码块、任务列表样式；标题层级按 `#`~`#4` 配色区分。
- 成功输出形如：`OK: NewGameplay_Review.md -> ...pdf (8 pages, 452 KB)`，页数可用 PyMuPDF/pdfinfo 复核。

## 方向二：PDF → Markdown

```powershell
python .github\skills\md-pdf-convert\scripts\pdf2md.py 'D:\Real_Project\九洲\NewGameplay_Review.pdf' -o out\NewGameplay_Review.md
```

| 参数 | 说明 |
|---|---|
| `input` | 文本型 `.pdf` |
| `-o/--output` | 输出 `.md`，默认与 pdf 同名同目录；**已存在会拒绝覆盖**，需 `--force` |
| `--pages 1-3,5` | 只转指定页 |
| `--no-images` | 不导出内嵌图片（默认导出到 `<输出名>_assets/`，以相对路径引用） |
| `--assets DIR` | 自定义图片目录 |
| `--table-mode` | `lines`（默认，靠表格边框，可靠）；`text`（实验性：无边框表格猜测，可能吞掉相邻正文，必须人工复核）；`off`（关闭表格识别） |
| `--force` | 允许覆盖已存在输出文件 |

还原规则：

- **标题**：按字号聚类（≥ 正文字号 1.08 倍的短块；或整块加粗的短行）映射到 `#`…`######`，两侧标题层级保持相对关系。
- **段落**：块内折行按中英混排规则拼接（中文/全角标点紧贴，拉丁文/数字补空格，`→` 两侧补空格），同页断开的小块与跨页断段自动续接。
- **列表**：文本序号（`1.` / `a)` 等）直接转；Chromium/Word 画成小矢量的项目符号（`•`）通过图形位置识别转 `- `。
- **表格**：转 GFM 管道表；首行作表头；合并单元格的空缺补空字符串；TOC 状点线与正文误判会被过滤。
- **代码块**：等宽字体（Consolas/Courier/NSimSun 等）连续块合并为 ``` 围栏。
- **行内格式**：粗体/斜体（字体名或 flags 可判别的）、行内代码、URI 链接与本地文件链接（取文件名）。
- **清理**：页码（`1`、`— 2 —`、`第 3 页` 等）与跨页重复的页眉页脚自动丢弃；目录点线 `..... 11` 归一成 `标题 11`，每条独立成段。
- **图片**：按出现位置写出 `![图像 pN](xxx_assets/xxx_p001_0.png)`；可通过 `--no-images` 关闭。

### 已知限制

- **扫描件 / 纯图片 PDF**：没有文本层直接报错退出（本机未装 OCR；需先 OCR 再加文本层）。
- **无边框表格**（Word 导出常见）：默认 `lines` 模式拿不到表格，会退化为逐行文本；可试 `--table-mode text` 但结果必须人工核对。
- **引用块（blockquote）与分隔线**：PDF 无对应语义，转出为普通段落；块内文字仍完整。
- **CJK 斜体**：中文没有斜体字形，浏览器用合成倾斜，PDF 提取不到斜体标记，会丢失。
- **多栏排版**：按 PDF 文本流顺序读取，复杂多栏可能需要手工调整顺序。
- **软换行**：Markdown 软换行在 PDF 中就是同一段，回转后会合成一段并补空格。

## 往返自检（推荐流程）

1. md → pdf：
   ```powershell
   python .github\skills\md-pdf-convert\scripts\md2pdf.py doc.md -o $env:TEMP\check\doc.pdf
   ```
2. pdf → md（写到临时目录，避免覆盖源文件）：
   ```powershell
   python .github\skills\md-pdf-convert\scripts\pdf2md.py $env:TEMP\check\doc.pdf -o $env:TEMP\check\doc_rt.md
   ```
3. 去标记后比对正文（本机验证 `NewGameplay_Review.md` 往返相似度 1.0；`NewGameplay.md` 除自动补的标题 `# NewGameplay` 外一致）：
   ```powershell
   @'
   import re, difflib, sys
   def norm(t):
       t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
       return re.sub(r"[#>*`|\-\s]+", "", t)
   a = norm(open(sys.argv[1], encoding="utf-8").read())
   b = norm(open(sys.argv[2], encoding="utf-8").read())
   print("similarity:", round(difflib.SequenceMatcher(None, a, b).ratio(), 4))
   '@ | python - doc.md doc_rt.md
   ```
   并核对标题数、表格行、列表项数量是否一致。

## 决策树

- 用户说「把这份 md 导出成 PDF / 出一版 PDF」→ 用 `md2pdf.py`，默认输出同名 `.pdf`，不要改动源 md。
- 用户说「把 PDF 转回 Markdown / 提取内容」→ 用 `pdf2md.py` 输出到新文件；如目标已存在先确认再 `--force`。
- 用户说「这个 PDF 是扫描件」→ 说明需要 OCR，本工具只处理有文本层的 PDF。
- 用户说「表格没还原出来 / 表格很乱」→ 先确认 PDF 表格是否有边框；有边框用默认 `lines`，无边框试 `--table-mode text` 并要求人工复核。
- 用户只要某一页 / 某几页 → `--pages 1-3,5`。

## 注意事项

- 不要覆盖源 Markdown：`pdf2md.py` 默认拒绝覆盖已有文件；往返检查一律输出到临时目录并清理。
- 临时文件（pandoc html/css、浏览器 profile）由脚本自动清理；`--reveal` 才会保留，用完记得删除。
- 输出 PDF 的字体用系统「Microsoft YaHei」，缺字体时替换字体栈即可（改 `--css`）。
- 图片资源目录是转换产物的一部分，移动 md 时连同 `*_assets/` 一起移动。
