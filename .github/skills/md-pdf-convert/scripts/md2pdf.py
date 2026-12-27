#!/usr/bin/env python3
"""Markdown (GFM) -> PDF via pandoc + Edge/Chrome headless print-to-pdf.

This is the recipe already validated on this machine (pandoc 3.10 + Edge 159):
    markdown -> pandoc (gfm -> standalone html5 + CSS) -> browser --headless --print-to-pdf

Usage:
    python md2pdf.py INPUT.md [-o OUTPUT.pdf] [--title TITLE] [--css STYLE.css]
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DEFAULT_CSS = """\
@page { size: A4; margin: 18mm 16mm 18mm 16mm; }
html { font-size: 11pt; }
body { font-family: "Microsoft YaHei", "Microsoft YaHei UI", "SimSun", "Noto Sans CJK SC", sans-serif; color: #1f1f1f; line-height: 1.65; }
h1, h1.title { font-size: 1.9em; margin: 0 0 .4em 0; color: #2e2a24; border-bottom: 2px solid #8a6d3b; padding-bottom: .35em; }
h2 { font-size: 1.35em; border-bottom: 1px solid #d8cdb8; padding-bottom: .2em; margin-top: 1.4em; color: #2e2a24; }
h3 { font-size: 1.12em; margin-top: 1.1em; color: #3a332a; }
h4 { font-size: 1.02em; margin-top: .9em; }
table { border-collapse: collapse; width: 100%; margin: .8em 0; font-size: 10pt; }
th, td { border: 1px solid #c9bfae; padding: 4px 7px; vertical-align: top; }
th { background: #f4efe4; }
code { background: #f3f1ec; padding: 1px 4px; border-radius: 3px; font-size: .92em; }
pre { background: #f6f4ef; border: 1px solid #ddd5c7; padding: .6em .8em; overflow-x: auto; white-space: pre-wrap; }
blockquote { border-left: 4px solid #b9a98c; margin-left: 0; padding-left: .9em; color: #555; }
a { color: #2f4a6d; text-decoration: none; }
hr { border: none; border-top: 1px solid #d8cdb8; margin: 1.4em 0; }
"""

BROWSER_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
)


def find_pandoc(explicit: str | None) -> str:
    for cand in (explicit, shutil.which("pandoc"), r"C:\Program Files\Pandoc\pandoc.exe"):
        if cand and Path(cand).exists():
            return str(cand)
    sys.exit("error: pandoc not found (pass --pandoc or install pandoc)")


def find_browser(explicit: str | None) -> str:
    cands = [explicit, os.environ.get("MD2PDF_BROWSER")]
    cands += list(BROWSER_CANDIDATES)
    cands += [shutil.which(n) for n in ("msedge", "chrome", "chromium", "chromium-browser", "google-chrome")]
    for cand in cands:
        if cand and Path(cand).exists():
            return str(cand)
    sys.exit("error: no Chromium-based browser found (pass --browser or set MD2PDF_BROWSER)")


def run(cmd: list[str], timeout: int = 180, cwd: Path | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=str(cwd) if cwd else None)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()
        sys.exit(f"error: command failed ({proc.returncode}): {cmd[0]}\n{err}")
    return proc


def build_html(pandoc: str, src: Path, html: Path, css: Path, md_text: str, title: str | None) -> None:
    args = [pandoc, str(src), "-f", "gfm", "-t", "html5", "-s", "--css", str(css), "-o", str(html)]

    version = run([pandoc, "--version"]).stdout.decode("utf-8", "replace")
    major = int(m.group(1)) if (m := re.search(r"pandoc(?:\.exe)?\s+(\d+)\.", version)) else 0
    args.append("--embed-resources" if major >= 3 else "--self-contained")

    # A document with its own H1 must not also get a pandoc title block (otherwise the title shows twice).
    has_h1 = re.search(r"^#\s+\S", md_text, re.M) is not None
    if title and not has_h1:
        args += ["--metadata", f"title={title}"]
    elif not has_h1:
        args += ["--metadata", f"title={src.stem}"]
    else:
        args += ["--metadata", f"pagetitle={title or src.stem}"]

    # cwd = source folder so relative images/icons referenced by the md resolve and get embedded
    proc = run(args, cwd=src.parent)
    err = proc.stderr.decode("utf-8", "replace")
    for line in err.splitlines():
        if "Could not fetch resource" in line:
            print(f"warning: {line.strip()}", file=sys.stderr)


def print_pdf(browser: str, html: Path, pdf: Path, timeout: int) -> None:
    profile = html.parent / "browser-profile"
    url = html.resolve().as_uri()
    # Chromium's headless process sometimes returns before the PDF is flushed, so poll for a stable file.
    run(
        [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--no-pdf-header-footer",
            f"--user-data-dir={profile}",
            f"--print-to-pdf={pdf}",
            url,
        ],
        timeout=timeout,
    )
    deadline = time.time() + timeout
    last_size = -1
    while time.time() < deadline:
        if pdf.exists():
            size = pdf.stat().st_size
            if size > 0 and size == last_size:
                return
            last_size = size
        time.sleep(0.25)
    sys.exit(f"error: browser did not produce {pdf} within {timeout}s")


def describe_pdf(pdf: Path) -> str:
    try:
        import pymupdf

        with pymupdf.open(pdf) as doc:
            return f"{doc.page_count} pages, {pdf.stat().st_size // 1024} KB"
    except Exception:
        return f"{pdf.stat().st_size // 1024} KB"


def main() -> None:
    ap = argparse.ArgumentParser(description="Convert Markdown (GFM) to PDF via pandoc + Edge/Chrome headless.")
    ap.add_argument("input", help="input .md file")
    ap.add_argument("-o", "--output", help="output .pdf (default: next to input, same stem)")
    ap.add_argument("--title", help="document title: rendered as a title block when the md has no H1, otherwise only set as the PDF metadata title")
    ap.add_argument("--css", help="custom CSS file (default: built-in A4 / Microsoft YaHei style)")
    ap.add_argument("--pandoc", help="pandoc executable path")
    ap.add_argument("--browser", help="Chromium-based browser executable path")
    ap.add_argument("--reveal", action="store_true", help="keep intermediate HTML/CSS next to the output")
    ap.add_argument("--timeout", type=int, default=180, help="browser timeout in seconds")
    args = ap.parse_args()

    src = Path(args.input).resolve()
    if not src.is_file():
        sys.exit(f"error: input not found: {src}")
    dst = Path(args.output).resolve() if args.output else src.with_suffix(".pdf")
    dst.parent.mkdir(parents=True, exist_ok=True)

    pandoc = find_pandoc(args.pandoc)
    browser = find_browser(args.browser)
    md_text = src.read_text(encoding="utf-8")

    tmp: tempfile.TemporaryDirectory | None = None
    if args.reveal:
        work = dst.parent / (dst.stem + ".build")
        work.mkdir(parents=True, exist_ok=True)
    else:
        tmp = tempfile.TemporaryDirectory(prefix="md2pdf-")
        work = Path(tmp.name)

    try:
        css_path = work / "style.css"
        if args.css:
            css_path.write_text(Path(args.css).read_text(encoding="utf-8"), encoding="utf-8")
        else:
            css_path.write_text(DEFAULT_CSS, encoding="utf-8")
        html = work / (src.stem + ".html")
        build_html(pandoc, src, html, css_path, md_text, args.title)

        staged = work / (dst.stem + ".pdf")
        print_pdf(browser, html, staged, args.timeout)
        os.replace(staged, dst)
    finally:
        if tmp is not None:
            tmp.cleanup()

    print(f"OK: {src.name} -> {dst} ({describe_pdf(dst)})")


if __name__ == "__main__":
    main()
