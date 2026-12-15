"""boox-bridge: Inkwell-style two-way document review bridge for Onyx Boox Note Air.

Renders Markdown to pen-friendly 3:4 e-ink PDFs into Syncthing's /storage/boox/inbox,
detects NeoReader stylus annotations against the clean baseline, and renders pages
(both inbox reviews and native Boox notes) to PNGs for multimodal coding agents.
"""
import base64
import hashlib
import html
import io
import json
import os
import re
import secrets
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

import fitz  # PyMuPDF
import markdown
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image, ImageChops
from pydantic import BaseModel
from weasyprint import HTML

BOOX_ROOT = Path(os.environ.get("BOOX_ROOT", "/storage/boox"))
INBOX_DIR = BOOX_ROOT / "inbox"
NOTES_DIR = BOOX_ROOT / "notes"
ARCHIVE_DIR = BOOX_ROOT / "archive"
ORIGINALS_DIR = BOOX_ROOT / ".originals"
META_DIR = BOOX_ROOT / ".meta"
TOKEN_FILE = Path(os.environ.get("TOKEN_FILE", "/run/secrets/boox-bridge.token"))
FOOTER_TEXT = os.environ.get("BOOX_FOOTER", "Boox Review")

for d in (INBOX_DIR, NOTES_DIR, ARCHIVE_DIR, ORIGINALS_DIR, META_DIR):
    d.mkdir(parents=True, exist_ok=True)

_TOKEN = TOKEN_FILE.read_text(encoding="utf-8").strip()

FOLDER_MAP = {
    "inbox": INBOX_DIR,
    "notes": NOTES_DIR,
    "archive": ARCHIVE_DIR,
}

app = FastAPI(title="boox-bridge", docs_url=None, redoc_url=None, openapi_url=None)


def require_auth(authorization: str | None = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    given = authorization[len("Bearer "):].strip()
    if not secrets.compare_digest(given, _TOKEN):
        raise HTTPException(status_code=403, detail="invalid token")


def _slugify(name: str) -> str:
    stem = re.sub(r"\.pdf$", "", name.strip(), flags=re.I)
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-._")
    if not slug:
        slug = "review-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return slug[:96]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_resolve(folder: str, rel_path: str) -> Path:
    if folder not in FOLDER_MAP:
        raise HTTPException(status_code=404, detail="unknown folder")
    root = FOLDER_MAP[folder].resolve()
    target = (root / rel_path.lstrip("/")).resolve()
    if not str(target).startswith(str(root) + os.sep) or not target.is_file():
        raise HTTPException(status_code=404, detail="file not found")
    return target


def _load_meta(filename: str) -> dict:
    mp = META_DIR / (filename + ".json")
    if mp.is_file():
        try:
            return json.loads(mp.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_meta(filename: str, meta: dict) -> None:
    mp = META_DIR / (filename + ".json")
    tmp = META_DIR / (filename + ".json.tmp")
    tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    os.replace(tmp, mp)


def _preprocess_checkboxes(md_text: str) -> str:
    """Turn GitHub-style - [ ] / - [x] checkboxes into crisp pen-tickable boxes."""
    out = []
    in_fence = False
    for line in md_text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            out.append(line)
            continue
        if not in_fence:
            line = re.sub(r"^(\s*[-*]\s+)\[ \]\s+", r"\1&#9744; ", line)
            line = re.sub(r"^(\s*[-*]\s+)\[[xX]\]\s+", r"\1&#9745; ", line)
        out.append(line)
    return "\n".join(out)


def render_markdown_to_pdf(
    md_text: str,
    title: str,
    source: str = "",
    author: str = "",
    decision_box: bool = True,
    notes_page: bool = True,
) -> bytes:
    """Render Markdown to a 3:4 Note Air (157mm x 210mm) pen-review PDF."""
    body_html = markdown.markdown(
        _preprocess_checkboxes(md_text),
        extensions=["fenced_code", "tables", "toc", "sane_lists", "nl2br"],
    )
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    meta_bits = [b for b in [source, f"by {author}" if author else "", now_str] if b]
    meta_line = "  ·  ".join(html.escape(b) for b in meta_bits)
    esc_title = html.escape(title)

    decision_html = ""
    if decision_box:
        decision_html = """
        <section class="decision-box">
          <div class="decision-title">REVIEW DECISION (PEN)</div>
          <div class="checks">
            <span>&#9744; Approve</span>
            <span>&#9744; Approve w/ notes</span>
            <span>&#9744; Revise</span>
            <span>&#9744; Discuss</span>
          </div>
          <div class="lines">
            <div class="line"></div>
            <div class="line"></div>
            <div class="line"></div>
          </div>
        </section>
        """

    notes_html = ""
    if notes_page:
        notes_html = """
        <div class="sketch-page">
          <div class="sketch-header">SKETCHES &amp; FOLLOW-UP NOTES</div>
        </div>
        """

    full_html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
  /* Onyx Boox Note Air 10.3" aspect ratio is 1404x1872 = 3:4 -> 157mm x 210mm */
  @page {{
    size: 157mm 210mm;
    margin: 14mm 36mm 14mm 12mm;
    @top-left {{
      content: "{esc_title.replace('"', "'")}";
      font-family: "Liberation Sans", "DejaVu Sans", sans-serif;
      font-size: 7.5pt;
      color: #444;
    }}
    @top-right {{
      content: "MARGIN NOTES";
      font-family: "Liberation Sans", "DejaVu Sans", sans-serif;
      font-size: 6.5pt;
      letter-spacing: 0.08em;
      color: #666;
    }}
    @bottom-left {{
      content: "{html.escape(FOOTER_TEXT).replace(chr(34), chr(39))}";
      font-family: "Liberation Sans", "DejaVu Sans", sans-serif;
      font-size: 7pt;
      color: #555;
    }}
    @bottom-right {{
      content: "Page " counter(page) " / " counter(pages);
      font-family: "Liberation Sans", "DejaVu Sans", sans-serif;
      font-size: 7.5pt;
      color: #333;
    }}
    /* Subtle guide line separating content from the 36mm right margin note column */
    background-image: linear-gradient(to right, transparent calc(100% - 31mm), #cccccc calc(100% - 31mm), #cccccc calc(100% - 30.7mm), transparent calc(100% - 30.7mm));
  }}
  @page sketch {{
    size: 157mm 210mm;
    margin: 12mm;
    background-image: radial-gradient(#999 0.35mm, transparent 0.35mm);
    background-size: 5mm 5mm;
    @top-right {{ content: ""; }}
  }}
  body {{
    font-family: "Liberation Serif", "DejaVu Serif", Georgia, serif;
    font-size: 9.8pt;
    line-height: 1.48;
    color: #000;
    margin: 0;
  }}
  .doc-head {{
    border-bottom: 1.5pt solid #000;
    padding-bottom: 5pt;
    margin-bottom: 10pt;
  }}
  .doc-head h1 {{
    font-family: "Liberation Sans", "DejaVu Sans", sans-serif;
    font-size: 15pt;
    line-height: 1.2;
    margin: 0 0 3pt 0;
    border: none;
    padding: 0;
  }}
  .doc-meta {{
    font-family: "Liberation Sans", "DejaVu Sans", sans-serif;
    font-size: 7.5pt;
    color: #333;
  }}
  h1, h2, h3, h4 {{
    font-family: "Liberation Sans", "DejaVu Sans", sans-serif;
    page-break-after: avoid;
    color: #000;
  }}
  h1 {{ font-size: 13pt; margin: 12pt 0 5pt; border-bottom: 0.75pt solid #000; padding-bottom: 2pt; }}
  h2 {{ font-size: 11.2pt; margin: 11pt 0 4pt; border-bottom: 0.4pt solid #666; padding-bottom: 1.5pt; }}
  h3 {{ font-size: 10pt; margin: 9pt 0 3pt; }}
  p {{ margin: 0 0 7pt 0; }}
  ul, ol {{ margin: 0 0 7pt 0; padding-left: 16pt; }}
  li {{ margin-bottom: 3pt; }}
  code {{
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 8.2pt;
    border: 0.4pt solid #aaa;
    padding: 0.5pt 2.5pt;
    border-radius: 1.5pt;
  }}
  pre {{
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 7.5pt;
    line-height: 1.35;
    border: 0.75pt solid #000;
    padding: 6pt 7pt;
    margin: 7pt 0;
    white-space: pre-wrap;
    word-break: break-word;
    page-break-inside: avoid;
  }}
  pre code {{ border: none; padding: 0; font-size: inherit; }}
  blockquote {{
    border-left: 2pt solid #000;
    margin: 7pt 0;
    padding: 2pt 0 2pt 8pt;
    font-style: italic;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    margin: 8pt 0;
    font-size: 8.5pt;
    page-break-inside: avoid;
  }}
  th, td {{
    border: 0.6pt solid #000;
    padding: 3.5pt 5pt;
    text-align: left;
    vertical-align: top;
  }}
  th {{
    font-family: "Liberation Sans", "DejaVu Sans", sans-serif;
    font-weight: bold;
    border-bottom: 1.2pt solid #000;
  }}
  hr {{ border: none; border-top: 0.6pt solid #000; margin: 10pt 0; }}
  .decision-box {{
    margin-top: 14pt;
    border: 1.2pt solid #000;
    padding: 8pt 10pt;
    page-break-inside: avoid;
    font-family: "Liberation Sans", "DejaVu Sans", sans-serif;
  }}
  .decision-title {{
    font-size: 8pt;
    font-weight: bold;
    letter-spacing: 0.08em;
    margin-bottom: 6pt;
  }}
  .checks {{
    display: flex;
    flex-wrap: wrap;
    gap: 10pt;
    font-size: 9.5pt;
    margin-bottom: 8pt;
  }}
  .lines .line {{
    border-bottom: 0.6pt dotted #555;
    height: 16pt;
  }}
  .sketch-page {{
    page: sketch;
    page-break-before: always;
  }}
  .sketch-header {{
    font-family: "Liberation Sans", "DejaVu Sans", sans-serif;
    font-size: 8pt;
    font-weight: bold;
    letter-spacing: 0.08em;
    border-bottom: 0.75pt solid #000;
    padding-bottom: 3pt;
    margin-bottom: 8pt;
  }}
</style>
</head>
<body>
  <div class="doc-head">
    <h1>{esc_title}</h1>
    <div class="doc-meta">{meta_line}</div>
  </div>
  {body_html}
  {decision_html}
  {notes_html}
</body>
</html>
"""
    return HTML(string=full_html).write_pdf()


def _analyze_pdf(pdf_path: Path, orig_path: Path | None = None) -> dict:
    """Return page count, annotation count, and 1-indexed list of visually changed/annotated pages."""
    doc = fitz.open(str(pdf_path))
    orig_doc = fitz.open(str(orig_path)) if orig_path and orig_path.is_file() else None
    try:
        page_count = len(doc)
        total_annots = 0
        changed_pages = []
        for idx in range(page_count):
            page = doc[idx]
            annots = list(page.annots() or [])
            total_annots += len(annots)
            has_annot = len(annots) > 0
            visually_changed = False
            if orig_doc is not None:
                if idx >= len(orig_doc):
                    visually_changed = True
                else:
                    # Fast 72 DPI comparison including annotations
                    p1 = page.get_pixmap(dpi=72, annots=True)
                    p2 = orig_doc[idx].get_pixmap(dpi=72, annots=True)
                    if p1.width != p2.width or p1.height != p2.height or p1.samples != p2.samples:
                        im1 = Image.frombytes("RGB", [p1.width, p1.height], p1.samples)
                        im2 = Image.frombytes("RGB", [p2.width, p2.height], p2.samples)
                        if im1.size != im2.size:
                            visually_changed = True
                        else:
                            diff = ImageChops.difference(im1, im2)
                            # Ignore tiny antialiasing jitter; require meaningful ink delta
                            bbox = diff.point(lambda x: 255 if x > 18 else 0).getbbox()
                            if bbox is not None:
                                visually_changed = True
            if has_annot or visually_changed:
                changed_pages.append(idx + 1)
        return {
            "pages": page_count,
            "annotation_count": total_annots,
            "changed_pages": changed_pages,
        }
    finally:
        doc.close()
        if orig_doc is not None:
            orig_doc.close()


class SendMarkdownRequest(BaseModel):
    title: str
    markdown: str
    filename: str | None = None
    source: str = ""
    author: str = ""
    decision_box: bool = True
    notes_page: bool = True


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/send", dependencies=[Depends(require_auth)])
async def send_markdown(req: SendMarkdownRequest):
    slug = _slugify(req.filename or req.title)
    filename = slug + ".pdf"
    pdf_bytes = render_markdown_to_pdf(
        req.markdown,
        title=req.title,
        source=req.source,
        author=req.author,
        decision_box=req.decision_box,
        notes_page=req.notes_page,
    )
    return _store_inbox_pdf(filename, pdf_bytes, title=req.title, source=req.source, author=req.author)


@app.post("/send-pdf", dependencies=[Depends(require_auth)])
async def send_pdf(
    file: UploadFile = File(...),
    title: str = Form(default=""),
    filename: str = Form(default=""),
    source: str = Form(default=""),
    author: str = Form(default=""),
):
    raw = await file.read()
    if not raw.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="file must be a PDF")
    slug = _slugify(filename or file.filename or title or "document")
    out_name = slug + ".pdf"
    return _store_inbox_pdf(out_name, raw, title=title or slug, source=source, author=author)


def _store_inbox_pdf(filename: str, pdf_bytes: bytes, title: str, source: str, author: str) -> dict:
    dest = INBOX_DIR / filename
    orig = ORIGINALS_DIR / filename
    tmp_dest = INBOX_DIR / (".tmp-" + filename)
    tmp_orig = ORIGINALS_DIR / (".tmp-" + filename)
    tmp_dest.write_bytes(pdf_bytes)
    tmp_orig.write_bytes(pdf_bytes)
    os.replace(tmp_orig, orig)
    os.replace(tmp_dest, dest)

    digest = hashlib.sha256(pdf_bytes).hexdigest()
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    pages = len(doc)
    doc.close()

    meta = {
        "filename": filename,
        "title": title,
        "source": source,
        "author": author,
        "sent_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "original_sha256": digest,
        "original_pages": pages,
    }
    _save_meta(filename, meta)
    return {
        "filename": filename,
        "title": title,
        "pages": pages,
        "sha256": digest,
        "server_path": str(dest),
        "boox_path": f"/sdcard/Download/Inbox/{filename}",
    }


@app.get("/list", dependencies=[Depends(require_auth)])
async def list_docs():
    inbox = []
    for p in sorted(INBOX_DIR.glob("*.pdf"), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.name.startswith("."):
            continue
        meta = _load_meta(p.name)
        st = p.stat()
        sha = _sha256(p)
        orig_sha = meta.get("original_sha256")
        annotated = bool(orig_sha and sha != orig_sha)
        entry = {
            "filename": p.name,
            "title": meta.get("title") or p.stem,
            "source": meta.get("source", ""),
            "author": meta.get("author", ""),
            "sent_at": meta.get("sent_at", ""),
            "size": st.st_size,
            "mtime": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "annotated": annotated,
            "sha256": sha,
        }
        inbox.append(entry)

    notes = []
    for p in sorted(NOTES_DIR.rglob("*"), key=lambda x: x.stat().st_mtime, reverse=True):
        if not p.is_file() or any(part.startswith(".") for part in p.relative_to(NOTES_DIR).parts):
            continue
        if p.suffix.lower() not in (".pdf", ".png", ".jpg", ".jpeg"):
            continue
        st = p.stat()
        rel = p.relative_to(NOTES_DIR).as_posix()
        notes.append({
            "path": rel,
            "size": st.st_size,
            "mtime": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        })

    archive = [
        p.name for p in sorted(ARCHIVE_DIR.glob("*.pdf"), key=lambda x: x.stat().st_mtime, reverse=True)
    ]
    return {"inbox": inbox, "notes": notes, "archive": archive}


@app.get("/status/{filename}", dependencies=[Depends(require_auth)])
async def doc_status(filename: str):
    p = _safe_resolve("inbox", filename)
    meta = _load_meta(p.name)
    sha = _sha256(p)
    orig = ORIGINALS_DIR / p.name
    analysis = _analyze_pdf(p, orig if orig.is_file() else None)
    st = p.stat()
    orig_sha = meta.get("original_sha256")
    annotated = bool((orig_sha and sha != orig_sha) or analysis["changed_pages"] or analysis["annotation_count"] > 0)
    return {
        "filename": p.name,
        "title": meta.get("title") or p.stem,
        "source": meta.get("source", ""),
        "author": meta.get("author", ""),
        "sent_at": meta.get("sent_at", ""),
        "mtime": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "size": st.st_size,
        "sha256": sha,
        "annotated": annotated,
        **analysis,
    }


@app.get("/file/{folder}/{rel_path:path}", dependencies=[Depends(require_auth)])
async def get_file(folder: str, rel_path: str):
    p = _safe_resolve(folder, rel_path)
    return FileResponse(str(p), filename=p.name)


@app.get("/render/{folder}/{rel_path:path}", dependencies=[Depends(require_auth)])
async def render_pages(
    folder: str,
    rel_path: str,
    dpi: int = Query(default=150, ge=72, le=300),
    pages: str = Query(default="all"),
):
    p = _safe_resolve(folder, rel_path)
    if p.suffix.lower() in (".png", ".jpg", ".jpeg"):
        return {
            "filename": p.name,
            "pages": 1,
            "changed_pages": [1],
            "images": [{"page": 1, "changed": True, "png_b64": base64.b64encode(p.read_bytes()).decode()}],
        }
    if p.suffix.lower() != ".pdf":
        raise HTTPException(status_code=400, detail="unsupported file type")

    orig = (ORIGINALS_DIR / p.name) if folder == "inbox" else None
    analysis = _analyze_pdf(p, orig if orig and orig.is_file() else None)
    changed_set = set(analysis["changed_pages"])
    total = analysis["pages"]

    if pages == "changed":
        selected = sorted(changed_set) or list(range(1, total + 1))
    elif pages == "all":
        selected = list(range(1, total + 1))
    else:
        selected = []
        for tok in pages.split(","):
            tok = tok.strip()
            if tok.isdigit():
                n = int(tok)
                if 1 <= n <= total:
                    selected.append(n)
        if not selected:
            selected = list(range(1, total + 1))

    doc = fitz.open(str(p))
    images = []
    try:
        for num in selected:
            pix = doc[num - 1].get_pixmap(dpi=dpi, annots=True)
            images.append({
                "page": num,
                "changed": num in changed_set,
                "width": pix.width,
                "height": pix.height,
                "png_b64": base64.b64encode(pix.tobytes("png")).decode(),
            })
    finally:
        doc.close()

    meta = _load_meta(p.name) if folder == "inbox" else {}
    return {
        "filename": p.name,
        "title": meta.get("title") or p.stem,
        "pages": total,
        "annotation_count": analysis["annotation_count"],
        "changed_pages": analysis["changed_pages"],
        "images": images,
    }


@app.post("/archive/{filename}", dependencies=[Depends(require_auth)])
async def archive_doc(filename: str):
    p = _safe_resolve("inbox", filename)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    dest = ARCHIVE_DIR / f"{p.stem}-{ts}.pdf"
    shutil.move(str(p), str(dest))
    orig = ORIGINALS_DIR / p.name
    if orig.is_file():
        orig.unlink()
    mp = META_DIR / (p.name + ".json")
    if mp.is_file():
        mp.unlink()
    return {"archived": dest.name, "removed_from_inbox": p.name}
