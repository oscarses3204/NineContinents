#!/usr/bin/env python3
"""PDF -> Markdown for text-based ("born-digital") PDFs, using PyMuPDF only.

Recovers headings (by font size / bold weight), paragraphs, ordered & bullet lists,
GFM pipe tables (via PyMuPDF table finder), fenced code blocks (monospace), inline
bold/italic/code, hyperlinks, and embedded images. Drops page numbers and repeated
running headers/footers, and re-joins paragraphs split across page breaks.

Usage:
    python pdf2md.py INPUT.pdf [-o OUTPUT.md] [--pages 1-3,5] [--no-images] [--no-tables]
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

os.environ.setdefault("PYMUPDF_SUGGEST_LAYOUT_ANALYZER", "0")
import pymupdf  # noqa: E402

CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")
MD_ESCAPE_RE = re.compile(r"([\\`*_\[\]<>])")
BULLET_RE = re.compile(r"^([•·●○◦▪▫■□◆◇‣⁃*+\-–—])\s+")
ORDERED_RE = re.compile(r"^(?:\d{1,2}|[a-zA-Z]|[ivxIVX]{1,4})[.)、]\s+")
PAGE_NUM_RE = re.compile(
    r"^\s*(?:第\s*)?\d{1,4}(?:\s*页)?\s*$"
    r"|^\s*[-—–·]\s*\d{1,4}\s*[-—–·]\s*$"
    r"|^\s*(?:page|p\.)\s*\d+(?:\s*(?:of|/)\s*\d+)?\s*$",
    re.I,
)
DOT_LEADER_RE = re.compile(r"[.．·…]{3,}\s*(\d+)")
DOT_RUN_RE = re.compile(r"[.．·…]{3,}")
MONO_HINTS = ("mono", "courier", "consol", "menlo", "fixed", "nsimsun", "inconsolata", "source code", "code")
BOLD_HINTS = ("bold", "black", "heavy", "semibold")
TERMINAL = set("。！？!?.:：;；…")
CJK_PUNCT = set("，。、；：！？（）「」『』【】《》〈〉“”‘’·…—")
BOLD_TERMINAL = set("。，、；：,.;:！？!?")


def is_cjk(ch: str) -> bool:
    return bool(CJK_RE.match(ch))


def join_text(a: str, b: str) -> str:
    """Join two wrapped-line fragments (explicit spaces are kept; CJK<->CJK joins tight)."""
    if not a:
        return b
    if not b:
        return a
    had_space = a[-1].isspace() or b[0].isspace()
    a, b = a.rstrip(), b.lstrip()
    if not a:
        return b
    if not b:
        return a
    if had_space:
        return a + " " + b
    x, y = a[-1], b[0]
    # A line break in Chinese/latin mixed text hides the word space; restore it around symbols and scripts.
    if x in "-‐" and y.islower():
        return a + b
    if x in "→←↔⇒⇐" or y in "→←↔⇒⇐":
        return a + " " + b
    if x == "/" and is_cjk(y):
        return a + ("" if len(a) >= 2 and not a[-2].isspace() else " ") + b
    if x in CJK_PUNCT or y in CJK_PUNCT:
        return a + b
    if is_cjk(x) and is_cjk(y):
        return a + b
    return a + " " + b


@dataclass(frozen=True)
class Style:
    bold: bool = False
    italic: bool = False
    mono: bool = False


def span_style(span) -> Style:
    flags = span.get("flags", 0)
    font = span.get("font", "").lower()
    bold = bool(flags & 16) or any(h in font for h in BOLD_HINTS)
    italic = bool(flags & 2) or "italic" in font or "oblique" in font
    mono = bool(flags & 8) or any(h in font for h in MONO_HINTS)
    return Style(bold, italic, mono)


def line_text(line) -> str:
    return "".join(s["text"] for s in line["spans"])


def block_text(block) -> str:
    out = ""
    for line in block.get("lines", []):
        out = join_text(out, line_text(line))
    return out.strip()


def md_escape(text: str) -> str:
    return MD_ESCAPE_RE.sub(r"\\\1", text)


# --------------------------------------------------------------------------- tables

@dataclass
class TableItem:
    bbox: tuple
    rows: list[list[str]]


def clean_cell(value) -> str:
    if value is None:
        return ""
    out = ""
    for raw in str(value).splitlines():
        ln = raw.strip()
        if ln:
            out = join_text(out, ln)
    return out.replace("|", "\\|")


def normalize_table(raw, strict: bool) -> list[list[str]] | None:
    """Validate/clean a PyMuPDF table grid; strict mode is for borderless ('text') guesses."""
    rows = [[clean_cell(c) for c in r] for r in raw if r is not None]
    rows = [r for r in rows if any(r)]  # drop fully empty grid rows
    if len(rows) < (3 if strict else 2):
        return None
    ncol = max(len(r) for r in rows)
    rows = [r + [""] * (ncol - len(r)) for r in rows]
    keep = [i for i in range(ncol) if any(r[i] for r in rows)]
    rows = [[r[i] for i in keep] for r in rows]
    ncol = len(rows[0])
    if ncol < (3 if strict else 2):
        return None
    # reject TOC-like detections and prose chopped into columns: require a mostly filled, compact grid
    if any(DOT_RUN_RE.search(c) for r in rows for c in r):
        return None
    multi = sum(1 for r in rows if sum(1 for c in r if c) >= 2) / len(rows)
    if multi < (0.8 if strict else 0.6):
        return None
    populated = [sum(1 for r in rows if r[i]) / len(rows) for i in range(ncol)]
    if sum(1 for p in populated if p >= (0.4 if strict else 0.3)) < (3 if strict else 2):
        return None
    lengths = sorted(len(c) for r in rows for c in r if c)
    if lengths[len(lengths) // 2] > 80:
        return None
    return rows


def extract_tables(page, mode: str = "lines") -> list[TableItem]:
    """mode=lines: bordered tables only (reliable). mode=text: borderless guesses (experimental)."""
    if mode == "off":
        return []
    strategy = "text" if mode == "text" else "lines"
    try:
        finder = page.find_tables(strategy=strategy)
    except Exception:
        return []
    found = []
    for tab in finder.tables:
        rows = normalize_table(tab.extract(), strict=(mode == "text"))
        if rows:
            found.append(TableItem(tuple(tab.bbox), rows))
    found.sort(key=lambda t: t.bbox[1])
    return found


def render_table(tab: TableItem) -> str:
    rows = [list(r) for r in tab.rows]
    header, body = rows[0], rows[1:]
    if not any(header):
        header, body = body[0], body[1:]
    if not body:
        return ""
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join(["---"] * len(header)) + " |"]
    lines += ["| " + " | ".join(r) + " |" for r in body]
    return "\n".join(lines)


def bbox_center_inside(bbox, outer, margin: float = 3.0) -> bool:
    cx = (bbox[0] + bbox[2]) / 2
    cy = (bbox[1] + bbox[3]) / 2
    return outer[0] - margin <= cx <= outer[2] + margin and outer[1] - margin <= cy <= outer[3] + margin


# --------------------------------------------------------------------------- document prepass

@dataclass
class Layout:
    body_size: float
    heading_levels: dict[float, int] = field(default_factory=dict)
    repeated_margin: set[str] = field(default_factory=set)
    tables: dict[int, list[TableItem]] = field(default_factory=dict)


def rounded(size: float) -> float:
    return round(size, 1)


def is_margin_block(block, page_height: float) -> bool:
    y0, y1 = block["bbox"][1], block["bbox"][3]
    return y1 <= page_height * 0.10 or y0 >= page_height * 0.90


def norm_key(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def block_size(block) -> float:
    sizes = [rounded(s["size"]) for l in block["lines"] for s in l["spans"] if s["text"].strip()]
    return max(sizes) if sizes else 0.0


def block_all_bold(block) -> bool:
    spans = [s for l in block["lines"] for s in l["spans"] if s["text"].strip()]
    return bool(spans) and all(span_style(s).bold for s in spans)


def is_heading_block(block, text: str, body: float) -> bool:
    if not text:
        return False
    size = block_size(block)
    nlines = len(block["lines"])
    if size >= body * 1.08:
        return nlines <= 4 and len(text) <= 150
    if block_all_bold(block) and nlines <= 2 and 1 <= len(text) <= 70 and text[-1] not in BOLD_TERMINAL:
        return True
    return False


def analyze(doc, pages: list[int], table_mode: str) -> Layout:
    size_chars: Counter[float] = Counter()
    margin_pages: dict[str, set[int]] = defaultdict(set)
    for pno in pages:
        page = doc[pno]
        h = page.rect.height
        for block in page.get_text("dict")["blocks"]:
            if block.get("type", 0) != 0:
                continue
            for line in block["lines"]:
                for span in line["spans"]:
                    if span["text"].strip():
                        size_chars[rounded(span["size"])] += len(span["text"])
            if is_margin_block(block, h):
                key = norm_key(block_text(block))
                if key:
                    margin_pages[key].add(pno)

    body = size_chars.most_common(1)[0][0] if size_chars else 11.0
    layout = Layout(body_size=body)
    threshold = max(2, int(len(pages) * 0.5))
    layout.repeated_margin = {k for k, v in margin_pages.items() if len(v) >= threshold}

    if table_mode != "off":
        for pno in pages:
            layout.tables[pno] = extract_tables(doc[pno], table_mode)

    heading_sizes: set[float] = set()
    for pno in pages:
        page = doc[pno]
        h = page.rect.height
        table_boxes = [t.bbox for t in layout.tables.get(pno, [])]
        for block in page.get_text("dict")["blocks"]:
            if block.get("type", 0) != 0:
                continue
            if any(bbox_center_inside(block["bbox"], tb) for tb in table_boxes):
                continue
            key = norm_key(block_text(block))
            if not key or (is_margin_block(block, h) and (PAGE_NUM_RE.match(key) or key in layout.repeated_margin)):
                continue
            if is_heading_block(block, key, body):
                heading_sizes.add(block_size(block))

    ordered = sorted(heading_sizes, reverse=True)
    layout.heading_levels = {size: min(idx + 1, 6) for idx, size in enumerate(ordered)}
    return layout


# --------------------------------------------------------------------------- inline rendering

def link_target(link: dict) -> str | None:
    kind = link.get("kind")
    if kind == pymupdf.LINK_URI:
        return link.get("uri")
    if kind == pymupdf.LINK_LAUNCH and link.get("file"):
        # PDFs store local file targets as "/C:/path/name.md"; emit a sibling-relative basename link.
        return os.path.basename(link["file"].replace("\\", "/").lstrip("/"))
    return None


def page_links(page) -> list[tuple[pymupdf.Rect, str]]:
    out = []
    for link in page.get_links():
        target = link_target(link)
        if target:
            out.append((pymupdf.Rect(link["from"]), target))
    return out


def find_link(rect: pymupdf.Rect, links: list[tuple[pymupdf.Rect, str]]) -> str | None:
    area = rect.get_area() or 1.0
    for lrect, target in links:
        if (rect & lrect).get_area() / area >= 0.5:
            return target
    return None


def render_piece(text: str, style: Style, link: str | None) -> str:
    core = text.strip()
    if not core:
        return text
    lead = text[: len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()):]
    if style.mono:
        raw = core
        body = f"`` {raw} ``" if "`" in raw else f"`{raw}`"
    else:
        body = md_escape(core)
        if style.bold and style.italic:
            body = f"***{body}***"
        elif style.bold:
            body = f"**{body}**"
        elif style.italic:
            body = f"*{body}*"
    if link:
        target = link
        if re.search(r"\s|[()]", target):
            target = f"<{target}>"
        body = f"[{body}]({target})"
    return lead + body + trail


def line_md(line, links) -> str:
    pieces: list[list] = []  # [text, Style, link]
    for span in line["spans"]:
        text = span["text"]
        if not text:
            continue
        style = span_style(span)
        link = find_link(pymupdf.Rect(span["bbox"]), links)
        if pieces and pieces[-1][1] == style and pieces[-1][2] == link:
            pieces[-1][0] += text
        else:
            pieces.append([text, style, link])
    return "".join(render_piece(t, st, lk) for t, st, lk in pieces)


def lines_md(lines, links) -> str:
    out = ""
    for line in lines:
        md = line_md(line, links)
        if md.strip():
            out = join_text(out, md)
    return out.strip()


# --------------------------------------------------------------------------- block rendering

def block_mono_ratio(block) -> float:
    mono = total = 0
    for line in block["lines"]:
        for span in line["spans"]:
            n = len(span["text"].strip())
            if not n:
                continue
            total += n
            if span_style(span).mono:
                mono += n
    return mono / total if total else 0.0


def render_code(block) -> tuple[str, str]:
    raw_lines = [line_text(l).rstrip() for l in block["lines"]]
    widths = []
    for l in block["lines"]:
        for s in l["spans"]:
            if s["text"].strip():
                widths.append(len(s["text"]) - len(s["text"].lstrip()))
    indent = min(widths) if widths else 0
    body = "\n".join(l[indent:] if len(l) >= indent else l for l in raw_lines)
    fence = "```"
    while fence in body:
        fence += "`"
    return fence, body


def format_code(fence: str, body: str) -> str:
    return f"{fence}\n{body}\n{fence}"


def is_list_block(lines) -> bool:
    for line in lines:
        text = line_text(line).strip()
        if not text:
            continue
        return bool(BULLET_RE.match(text) or ORDERED_RE.match(text))
    return False


def render_list(block, links) -> str:
    lines = block["lines"]
    base_x = min(l["bbox"][0] for l in lines)
    items: list[list[str]] = []  # [prefix, text]
    counter = 0
    for line in lines:
        md = line_md(line, links).strip()
        if not md:
            continue
        indent = "  " if line["bbox"][0] > base_x + 8 else ""
        mb = BULLET_RE.match(md)
        mo = ORDERED_RE.match(md)
        if mb:
            items.append([indent + "- ", md[mb.end():]])
            counter = 0
        elif mo:
            marker = mo.group(0).rstrip()[:-1].rstrip()
            counter += 1
            num = marker if marker.isdigit() else str(counter)
            items.append([indent + f"{num}. ", md[mo.end():]])
        elif items:
            items[-1][1] = join_text(items[-1][1], md)
    return "\n".join(prefix + text for prefix, text in items)


def image_filename(assets: Path, stem: str, page_no: int, index: int, ext: str) -> str:
    return f"{stem}_p{page_no:03d}_{index}.{ext.lstrip('.') or 'png'}"


def save_image(block, assets: Path, stem: str, page_no: int, index: int) -> str | None:
    data = block.get("image")
    if not data:
        return None
    ext = block.get("ext", "png")
    name = image_filename(assets, stem, page_no, index, ext)
    assets.mkdir(parents=True, exist_ok=True)
    (assets / name).write_bytes(data)
    return name


# --------------------------------------------------------------------------- bullet geometry

def bullet_positions(page) -> list[tuple[float, float]]:
    """Browsers/Word draw list bullets as small vector shapes; collect (right edge, center_y)."""
    marks: list[tuple[float, float]] = []
    try:
        drawings = page.get_drawings()
    except Exception:
        return marks
    for d in drawings:
        r = d["rect"]
        if 1.0 <= r.width <= 9 and 1.0 <= r.height <= 9 and (d.get("fill") is not None or d.get("color") is not None):
            marks.append((r.x1, (r.y0 + r.y1) / 2))
    return marks


def block_has_bullet(block, marks) -> bool:
    if not marks or not block.get("lines"):
        return False
    first = block["lines"][0]["bbox"]
    cy = (first[1] + first[3]) / 2
    return any(abs(my - cy) <= 4.0 and 0 <= first[0] - mx1 <= 30 for mx1, my in marks)


# --------------------------------------------------------------------------- main conversion

def parse_pages(spec: str, count: int) -> list[int]:
    pages: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            pages += list(range(int(a), int(b) + 1))
        else:
            pages.append(int(part))
    return [p - 1 for p in pages if 1 <= p <= count]


def convert(pdf: Path, out: Path, page_spec: str | None, with_images: bool,
            assets: Path | None, table_mode: str) -> dict:
    doc = pymupdf.open(pdf)
    try:
        all_pages = list(range(doc.page_count))
        pages = parse_pages(page_spec, doc.page_count) if page_spec else all_pages
        if not pages:
            sys.exit("error: no pages selected")

        text_pages = [p for p in pages if doc[p].get_text("text").strip()]
        if not text_pages:
            sys.exit("error: PDF has no text layer (scanned images?). OCR is required; this script only handles text PDFs.")

        layout = analyze(doc, pages, table_mode)
        body = layout.body_size
        chunks: list[str] = []
        stats = Counter()
        empty_pages: list[int] = []
        last: dict | None = None  # {"index", "bottom", "x0", "plain", "kind"}
        carry_index: int | None = None
        open_code: dict | None = None  # {"index", "fence", "lines"} for merging split code lines

        def can_continue(prev: dict | None, block) -> bool:
            """True when this block is the wrapped continuation of the previous paragraph/list item."""
            if prev is None or not prev["plain"] or prev["plain"][-1] in TERMINAL:
                return False
            gap = block["bbox"][1] - prev["bottom"]
            if gap < -2 or gap > max(6.0, body * 0.7):
                return False
            return abs(block["bbox"][0] - prev["x0"]) <= 6

        for pno in pages:
            page = doc[pno]
            h = page.rect.height
            if not page.get_text("text").strip():
                empty_pages.append(pno + 1)
            links = page_links(page)
            marks = bullet_positions(page)
            tables = layout.tables.get(pno, [])
            table_boxes = [t.bbox for t in tables]

            items: list[tuple[float, str, object]] = []
            for tab in tables:
                items.append((tab.bbox[1], "table", tab))
            img_index = 0
            for block in page.get_text("dict")["blocks"]:
                btype = block.get("type", 0)
                if btype == 1:
                    items.append((block["bbox"][1], "image", block))
                    continue
                if btype != 0:
                    continue
                if any(bbox_center_inside(block["bbox"], tb) for tb in table_boxes):
                    continue
                items.append((block["bbox"][1], "text", block))
            items.sort(key=lambda it: it[0])

            first_on_page = True
            for _, kind, obj in items:
                if kind == "table":
                    md = render_table(obj)  # type: ignore[arg-type]
                    if md:
                        chunks.append(md)
                        stats["tables"] += 1
                        last = None
                        carry_index = None
                        open_code = None
                        first_on_page = False
                    continue

                if kind == "image":
                    if with_images and assets is not None:
                        name = save_image(obj, assets, out.stem, pno + 1, img_index)
                        if name:
                            img_index += 1
                            rel = f"{assets.name}/{name}" if assets.parent == out.parent else name
                            chunks.append(f"![图像 p{pno + 1}]({rel})")
                            stats["images"] += 1
                            last = None
                            carry_index = None
                            open_code = None
                            first_on_page = False
                    continue

                block = obj
                plain = norm_key(block_text(block))
                if not plain:
                    continue
                if is_margin_block(block, h) and (PAGE_NUM_RE.match(plain) or plain in layout.repeated_margin):
                    continue

                size = block_size(block)
                if block_mono_ratio(block) >= 0.9 and size < body * 1.08:
                    fence, body_text = render_code(block)
                    if open_code is not None:
                        open_code["lines"] += body_text.split("\n")
                        chunks[open_code["index"]] = format_code(open_code["fence"], "\n".join(open_code["lines"]))
                    else:
                        chunks.append(format_code(fence, body_text))
                        open_code = {"index": len(chunks) - 1, "fence": fence, "lines": body_text.split("\n")}
                    stats["code"] += 1
                    last = None
                    carry_index = None
                    first_on_page = False
                    continue

                if is_heading_block(block, plain, body) and size in layout.heading_levels:
                    level = layout.heading_levels[size]
                    chunks.append("#" * level + " " + md_escape(DOT_LEADER_RE.sub(r" \1", plain)))
                    stats["headings"] += 1
                    last = None
                    carry_index = None
                    open_code = None
                    first_on_page = False
                    continue

                if is_list_block(block["lines"]):
                    md = render_list(block, links)
                    if md:
                        chunks.append(md)
                        stats["lists"] += 1
                        last = None
                        carry_index = None
                        open_code = None
                        first_on_page = False
                    continue

                md = DOT_LEADER_RE.sub(r" \1", lines_md(block["lines"], links))
                if not md:
                    continue
                if DOT_LEADER_RE.search(block_text(block)):
                    # TOC entry: keep it standalone so consecutive entries never fuse into one paragraph
                    chunks.append(md)
                    stats["paragraphs"] += 1
                    last = None
                    carry_index = None
                    open_code = None
                    first_on_page = False
                    continue
                open_code = None
                if block_has_bullet(block, marks):
                    md = "- " + md
                    block_kind = "list"
                else:
                    block_kind = "para"
                state = {
                    "bottom": block["bbox"][3],
                    "x0": block["bbox"][0],
                    "plain": plain,
                    "kind": block_kind,
                }
                if carry_index is not None and first_on_page and block_kind == "para" and block["bbox"][1] < h * 0.35:
                    chunks[carry_index] = join_text(chunks[carry_index], md)
                    last = {"index": carry_index, **state}
                    carry_index = None
                elif block_kind == "para" and can_continue(last, block):
                    target = last["index"]
                    chunks[target] = join_text(chunks[target], md)
                    last = {"index": target, "kind": last["kind"], **state}
                else:
                    chunks.append(md)
                    last = {"index": len(chunks) - 1, **state}
                stats["paragraphs"] += 1
                first_on_page = False

            if last and last["bottom"] > h * 0.82 and last["plain"][-1] not in TERMINAL:
                carry_index = last["index"]
            else:
                carry_index = None

        md_out = "\n\n".join(c.strip("\n") for c in chunks) + "\n"
        md_out = re.sub(r"\n{3,}", "\n\n", md_out).strip() + "\n"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md_out, encoding="utf-8")
    finally:
        doc.close()

    return {"stats": stats, "empty_pages": empty_pages, "chars": len(md_out)}


def main() -> None:
    ap = argparse.ArgumentParser(description="Convert a text-based PDF to Markdown (headings, lists, tables, links, images).")
    ap.add_argument("input", help="input .pdf file")
    ap.add_argument("-o", "--output", help="output .md (default: next to input, same stem)")
    ap.add_argument("--pages", help="page range, e.g. 1-3,5 (default: all)")
    ap.add_argument("--no-images", action="store_true", help="skip extracting embedded images")
    ap.add_argument("--assets", help="image folder (default: <output_stem>_assets next to output)")
    ap.add_argument(
        "--table-mode",
        choices=("lines", "text", "off"),
        default="lines",
        help="lines (default): bordered tables via line detection; "
             "text: experimental borderless-table guess (may swallow adjacent prose, review output); "
             "off: skip table detection",
    )
    ap.add_argument("--force", action="store_true", help="overwrite an existing output file")
    args = ap.parse_args()
    if args.table_mode == "text":
        print("warning: --table-mode text is experimental; borderless table guesses can swallow adjacent prose.", file=sys.stderr)

    pdf = Path(args.input).resolve()
    if not pdf.is_file():
        sys.exit(f"error: input not found: {pdf}")
    out = Path(args.output).resolve() if args.output else pdf.with_suffix(".md")
    if out.exists() and not args.force:
        sys.exit(f"error: output exists: {out} (pass --force to overwrite; never overwrite the source markdown by accident)")
    assets = Path(args.assets).resolve() if args.assets else out.parent / f"{out.stem}_assets"

    info = convert(pdf, out, args.pages, not args.no_images, assets, args.table_mode)
    st = info["stats"]
    print(
        f"OK: {pdf.name} -> {out} "
        f"({st['headings']} headings, {st['paragraphs']} paragraphs, {st['lists']} lists, "
        f"{st['tables']} tables, {st['code']} code blocks, {st['images']} images, {info['chars']} chars)"
    )
    if info["empty_pages"]:
        print(f"warning: pages without text layer (skipped content?): {info['empty_pages']}", file=sys.stderr)


if __name__ == "__main__":
    main()
