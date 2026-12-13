#!/usr/bin/env python3
"""
Cinema Academic Library — book importer.

Turns one authorised source file into reader-ready content:

    books/{id}/metadata.json
    books/{id}/chapters/001.html ...
    covers/{id}.jpg

Supported inputs: PDF, EPUB, DOCX, TXT, HTML (single file), or a directory of
HTML chapter files (e.g. one per OpenEdition chapter, named in reading order).

Usage:
    python3 tools/import_book.py SOURCE --meta meta.json --root . [--id ID]
           [--private] [--max-words 9000] [--force]

meta.json fields (title, author, license are required):
    title, author, year, lang (fr|en|ar), type (book|article|thesis),
    license (e.g. "CC BY 4.0"), source (landing page URL), publisher,
    subjects [..], keywords, relevance (0-100), summary, doi,
    cover (path or URL to the official cover image, optional),
    toc [{title, start_page}]  (optional, overrides PDF outline)

Policy: refuses to import into the public library unless `license` is an open
licence or public domain (see OPEN_LICENSES). Use --private for your own
legally obtained files; they go under private/ which is never published.
"""
import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
import urllib.request
from collections import Counter

OPEN_LICENSES = re.compile(
    r"(cc[ -]?by|creative commons|cc0|public domain|domaine public|licence ouverte|etalab)",
    re.I,
)
ALLOWED_TAGS = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "em", "i", "strong", "b", "sup", "sub",
    "blockquote", "ol", "ul", "li", "table", "thead", "tbody", "tr", "td", "th",
    "br", "hr", "span", "a", "div", "figure", "figcaption", "cite", "q", "small",
    "section", "aside", "dl", "dt", "dd",
}
ALLOWED_ATTRS = {"id", "href", "dir", "lang", "class", "colspan", "rowspan"}
ARABIC_RE = re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")


# ---------------------------------------------------------------- helpers
def slugify(s, maxlen=60):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s).strip("-").lower()
    return s[:maxlen].strip("-") or "book"


def words(text):
    return len(re.findall(r"\w+", text, re.U))


def strip_tags(h):
    return html.unescape(re.sub(r"<[^>]+>", " ", h))


def para_dir(text):
    letters = re.findall(r"[^\W\d_]", text, re.U)
    if not letters:
        return None
    ar = sum(1 for c in letters if ARABIC_RE.match(c))
    return "rtl" if ar / len(letters) > 0.5 else None


def p(text, cls=None):
    text = text.strip()
    if not text:
        return ""
    d = para_dir(text)
    attrs = (' dir="rtl" lang="ar"' if d else "") + (f' class="{cls}"' if cls else "")
    return f"<p{attrs}>{html.escape(text, quote=False)}</p>"


def sanitize_html(fragment):
    """Keep structural/academic markup, drop scripts, styles, images, forms."""
    from bs4 import BeautifulSoup, Comment

    soup = BeautifulSoup(fragment, "lxml")
    for t in soup(["script", "style", "noscript", "iframe", "form", "button", "input",
                   "nav", "header", "footer", "img", "svg", "video", "audio", "link", "meta"]):
        t.decompose()
    for c in soup.find_all(string=lambda x: isinstance(x, Comment)):
        c.extract()
    for tag in soup.find_all(True):
        if tag.name not in ALLOWED_TAGS:
            tag.unwrap()
            continue
        for a in list(tag.attrs):
            if a not in ALLOWED_ATTRS:
                del tag.attrs[a]
        if tag.name == "a" and tag.get("href", "").lower().startswith("javascript:"):
            del tag.attrs["href"]
    body = soup.body or soup
    out = "".join(str(c) for c in body.contents)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


# ---------------------------------------------------------------- PDF
def _norm_hf(line):
    return re.sub(r"\d+", "#", line.strip().lower())


def extract_pdf(path, meta, log):
    import fitz  # PyMuPDF

    doc = fitz.open(path)
    n = doc.page_count
    pages = []  # per page: list of (y0, y1, text) text blocks in reading order
    ocr_pages = []
    for i in range(n):
        page = doc[i]
        h = page.rect.height or 1
        blocks = [(b[1] / h, b[3] / h, b[4]) for b in page.get_text("blocks", sort=True) if b[6] == 0]
        if sum(len(b[2].strip()) for b in blocks) < 15 and page.get_images():
            txt = ocr_page(page, meta.get("lang", "fr"), log)
            if txt:
                ocr_pages.append(i + 1)
                blocks = [(0.5, 0.5, para) for para in re.split(r"\n\s*\n", txt)]
        pages.append(blocks)

    # Running headers/footers: blocks in the top/bottom 8% of the page whose
    # text (digits normalised) repeats on >= 30% of pages, or bare page numbers.
    counts = Counter()
    for blocks in pages:
        for y0, y1, t in blocks:
            if y1 < 0.08 or y0 > 0.92:
                counts[_norm_hf(t)] += 1
    threshold = max(3, int(0.3 * n))
    repeated = {k for k, v in counts.items() if v >= threshold and len(k) < 100}
    page_num_re = re.compile(r"^\s*[-–—]?\s*(\d{1,4}|[ivxlcdm]{1,7})\s*[-–—]?\s*$", re.I)

    def join_lines(t):
        out = ""
        for l in t.splitlines():
            l = l.strip()
            if not l:
                continue
            if out.endswith("-") and not out.endswith(" -") and l[:1].islower():
                out = out[:-1] + l
            else:
                out = (out + " " + l) if out else l
        return out

    page_paras = []
    for blocks in pages:
        paras = []
        for y0, y1, t in blocks:
            edge = y1 < 0.08 or y0 > 0.92
            if edge and (_norm_hf(t) in repeated or page_num_re.match(t.strip())):
                continue
            jt = join_lines(t)
            if jt:
                paras.append(jt)
        page_paras.append(paras)
    # Merge a paragraph that continues across a page break is NOT done on
    # purpose: page markers must stay exactly where the printed page turns.
    stats_words = sum(words(" ".join(b[2] for b in bl)) for bl in pages)

    # Table of contents: explicit meta.toc > PDF outline > single section.
    toc = meta.get("toc")
    if not toc:
        outline = doc.get_toc(simple=True)  # [level, title, page]
        if outline:
            top = min(l for l, _, _ in outline)
            levels = [x for x in outline if x[0] <= top + 1]
            toc = [{"title": t.strip(), "start_page": max(1, pg)} for _, t, pg in levels if pg > 0]
    if not toc:
        log.append("No outline found: book kept as page-ranged sections.")
        toc = [{"title": meta["title"], "start_page": 1}]
    toc = sorted({t["start_page"]: t for t in toc}.values(), key=lambda t: t["start_page"])

    sections = []
    for k, entry in enumerate(toc):
        start = entry["start_page"]
        end = toc[k + 1]["start_page"] - 1 if k + 1 < len(toc) else n
        if k == 0 and start > 1:
            sections.append({"title": "Pages liminaires", "html": _pages_html(page_paras, 1, start - 1)})
        body = _pages_html(page_paras, start, end)
        sections.append({"title": entry["title"], "html": body})

    cover = None
    try:
        pix = doc[0].get_pixmap(dpi=110)
        cover = pix.tobytes("jpg") if hasattr(pix, "tobytes") else None
    except Exception:
        pass
    stats = {"pages": n, "ocr_pages": ocr_pages, "source_words": stats_words}
    return sections, cover, stats


def _pages_html(page_paras, start, end):
    out = []
    for pg in range(start, end + 1):
        paras = page_paras[pg - 1] if 0 < pg <= len(page_paras) else []
        out.append(f'<span class="pg" id="p{pg}">[p. {pg}]</span>')
        for para in paras:
            # Footnote lines in PDFs usually start with a number then text.
            cls = "note" if re.match(r"^\d{1,3}[\s.)]\s*\S", para) and len(para) < 600 else None
            out.append(p(para, cls))
    return "\n".join(x for x in out if x)


def ocr_page(page, lang, log):
    if not shutil.which("tesseract"):
        log.append(f"Page {page.number + 1} is a scan but tesseract is not installed (OCR skipped).")
        return ""
    import tempfile

    tess_lang = {"fr": "fra", "en": "eng", "ar": "ara"}.get(lang, "fra+eng")
    with tempfile.TemporaryDirectory() as d:
        img = os.path.join(d, "p.png")
        page.get_pixmap(dpi=300).save(img)
        r = subprocess.run(["tesseract", img, "stdout", "-l", tess_lang],
                           capture_output=True, text=True)
        return r.stdout


# ---------------------------------------------------------------- EPUB
def extract_epub(path, meta, log):
    import ebooklib
    from ebooklib import epub

    book = epub.read_epub(path, {"ignore_ncx": False})
    titles = {}

    def walk(items):
        for it in items:
            if isinstance(it, tuple):
                sec, children = it
                if getattr(sec, "href", None):
                    titles[sec.href.split("#")[0]] = sec.title
                walk(children)
            elif hasattr(it, "href"):
                titles[it.href.split("#")[0]] = it.title

    walk(book.toc)
    sections = []
    for idref, _ in book.spine:
        item = book.get_item_with_id(idref)
        if not item or item.get_type() != ebooklib.ITEM_DOCUMENT:
            continue
        body = sanitize_html(item.get_content().decode("utf-8", "replace"))
        if words(strip_tags(body)) < 5:
            continue
        title = titles.get(item.get_name())
        if not title:
            m = re.search(r"<h[1-3][^>]*>(.*?)</h[1-3]>", body, re.S)
            title = strip_tags(m.group(1)).strip() if m else f"Section {len(sections) + 1}"
        sections.append({"title": re.sub(r"\s+", " ", title).strip(), "html": body})
    cover = None
    for it in book.get_items_of_type(ebooklib.ITEM_COVER) or []:
        cover = it.get_content()
    if cover is None:
        for it in book.get_items_of_type(ebooklib.ITEM_IMAGE):
            if "cover" in it.get_name().lower():
                cover = it.get_content()
                break
    return sections, cover, {"source_words": sum(words(strip_tags(s["html"])) for s in sections)}


# ---------------------------------------------------------------- HTML / DOCX / TXT
def split_html_on_headings(body, default_title):
    parts = re.split(r"(?=<h[12][^>]*>)", body)
    sections = []
    for part in parts:
        if words(strip_tags(part)) < 5:
            continue
        m = re.match(r"<h[12][^>]*>(.*?)</h[12]>", part, re.S)
        title = strip_tags(m.group(1)).strip() if m else default_title
        sections.append({"title": re.sub(r"\s+", " ", title), "html": part.strip()})
    return sections


def extract_html(path, meta, log):
    if os.path.isdir(path):
        files = sorted(f for f in os.listdir(path) if f.lower().endswith((".html", ".htm", ".xhtml")))
        sections = []
        for f in files:
            raw = open(os.path.join(path, f), encoding="utf-8", errors="replace").read()
            body = sanitize_html(raw)
            m = re.search(r"<h[1-3][^>]*>(.*?)</h[1-3]>", body, re.S)
            title = strip_tags(m.group(1)).strip() if m else os.path.splitext(f)[0]
            sections.append({"title": re.sub(r"\s+", " ", title), "html": body})
    else:
        raw = open(path, encoding="utf-8", errors="replace").read()
        sections = split_html_on_headings(sanitize_html(raw), meta["title"])
    return sections, None, {"source_words": sum(words(strip_tags(s["html"])) for s in sections)}


def extract_docx(path, meta, log):
    r = subprocess.run(["pandoc", path, "-t", "html5", "--wrap=none"], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("pandoc failed: " + r.stderr)
    sections = split_html_on_headings(sanitize_html(r.stdout), meta["title"])
    return sections, None, {"source_words": sum(words(strip_tags(s["html"])) for s in sections)}


CHAPTER_RE = re.compile(
    r"^\s*((chapitre|chapter|partie|part|livre|book|introduction|conclusion|"
    r"bibliographie|bibliography|annexe|appendix|الفصل|مقدمة|خاتمة)\b.*|[IVXLC]+\.\s+\S.*)$",
    re.I,
)


def extract_txt(path, meta, log):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp1256" if meta.get("lang") == "ar" else "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    text = text.replace("\r\n", "\n")
    sections, title, buf = [], "Début", []

    def flush():
        paras = [x for x in re.split(r"\n\s*\n", "\n".join(buf)) if x.strip()]
        if paras:
            sections.append({"title": title, "html": "\n".join(p(re.sub(r"\s*\n\s*", " ", x)) for x in paras)})

    for line in text.split("\n"):
        if CHAPTER_RE.match(line) and len(line.strip()) < 120:
            flush()
            title, buf = line.strip(), []
        else:
            buf.append(line)
    flush()
    return sections, None, {"source_words": words(text)}


# ---------------------------------------------------------------- splitting & output
def split_large(sections, max_words):
    out = []
    for s in sections:
        w = words(strip_tags(s["html"]))
        if w <= max_words:
            out.append(s)
            continue
        blocks = [b for b in re.split(r"((?:</p>|</blockquote>|</table>|</ol>|</ul>|</span>|</aside>)\s*)", s["html"])]
        # re-attach closing tags to the block they end
        merged = []
        for b in blocks:
            if merged and re.fullmatch(r"(?:</\w+>)\s*", b):
                merged[-1] += b
            elif b.strip():
                merged.append(b)
        blocks = merged
        chunks, cur, cw = [], [], 0
        for b in blocks:
            bw = words(strip_tags(b))
            if cur and cw + bw > max_words:
                chunks.append("\n".join(cur))
                cur, cw = [], 0
            cur.append(b)
            cw += bw
        if cur:
            chunks.append("\n".join(cur))
        for i, c in enumerate(chunks, 1):
            pages = re.findall(r"\[p\. (\d+)\]", c)
            title = s["title"]
            if pages:  # long untitled PDF parts: show the page range so the TOC is navigable
                rng = pages[0] if pages[0] == pages[-1] else f"{pages[0]}–{pages[-1]}"
                title = f"{title[:60]} — p. {rng}"
            out.append({"title": f"{title} ({i}/{len(chunks)})", "html": c})
    return out


def wrap_chapter(title, body, lang, meta, idx, total):
    d = ' dir="rtl"' if lang == "ar" else ""
    credit = (f'<p class="credit"><small>{html.escape(meta["title"])} — {html.escape(meta["author"])}'
              f'{" (" + str(meta["year"]) + ")" if meta.get("year") else ""}. '
              f'Licence : {html.escape(meta["license"])}. Section {idx}/{total}.</small></p>')
    has_heading = re.match(r"\s*<h[1-3]", body) is not None
    head = "" if has_heading else f"<h2>{html.escape(title)}</h2>\n"
    return f'<div lang="{lang}"{d} class="cal-chapter">\n{head}{body}\n{credit}\n</div>\n'


def fingerprint(meta):
    return slugify(meta["title"], 200) + "|" + slugify(meta.get("author", ""), 80)


def save_cover(cover_bytes, meta, dest, log):
    src = meta.get("cover")
    data = None
    if src:
        try:
            if re.match(r"https?://", src):
                req = urllib.request.Request(src, headers={"User-Agent": "CinemaAcademicLibrary/1.0"})
                data = urllib.request.urlopen(req, timeout=30).read()
            else:
                data = open(src, "rb").read()
        except Exception as e:
            log.append(f"Cover download failed ({e}); using extracted cover.")
    data = data or cover_bytes
    from PIL import Image, ImageDraw, ImageFont
    import io
    import textwrap

    if not data:
        # No official cover: draw a plain typographic one (title/author/year),
        # flagged in metadata as generated so it is never mistaken for the real one.
        log.append("No official cover found: generated a typographic cover.")
        img = Image.new("RGB", (600, 900), (28, 32, 52))
        d = ImageDraw.Draw(img)
        def font(sz):
            for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
                      "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
                if os.path.exists(f):
                    return ImageFont.truetype(f, sz)
            return ImageFont.load_default()
        d.rectangle([30, 30, 570, 870], outline=(232, 190, 90), width=4)
        y = 160
        for line in textwrap.wrap(meta["title"], 22)[:8]:
            d.text((300, y), line, fill=(255, 255, 255), font=font(40), anchor="mm"); y += 54
        y += 40
        for line in textwrap.wrap(meta.get("author", ""), 30)[:3]:
            d.text((300, y), line, fill=(232, 190, 90), font=font(28), anchor="mm"); y += 40
        if meta.get("year"):
            d.text((300, 800), str(meta["year"]), fill=(200, 200, 210), font=font(26), anchor="mm")
        img.save(dest, "JPEG", quality=85)
        return "generated"

    img = Image.open(io.BytesIO(data)).convert("RGB")
    img.thumbnail((600, 900))
    img.save(dest, "JPEG", quality=85)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("--meta", required=True)
    ap.add_argument("--root", default=".")
    ap.add_argument("--id")
    ap.add_argument("--private", action="store_true")
    ap.add_argument("--max-words", type=int, default=9000)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()

    meta = json.load(open(a.meta, encoding="utf-8"))
    for k in ("title", "author", "license"):
        if not meta.get(k):
            raise SystemExit(f"meta.json is missing '{k}'")
    if not a.private and not OPEN_LICENSES.search(meta["license"]):
        raise SystemExit(f"Refused: licence '{meta['license']}' is not open. Use --private for personal files.")
    meta.setdefault("lang", "fr")
    meta.setdefault("type", "book")

    root = os.path.join(a.root, "private") if a.private else a.root
    book_id = a.id or slugify(f"{meta.get('author', '').split(',')[0].split(' ')[-1]}-{meta.get('year', '')}-{meta['title']}")
    bdir = os.path.join(root, "books", book_id)

    # Duplicate detection against existing metadata.
    fp = fingerprint(meta)
    books_dir = os.path.join(root, "books")
    if os.path.isdir(books_dir):
        for other in os.listdir(books_dir):
            mp = os.path.join(books_dir, other, "metadata.json")
            if other != book_id and os.path.exists(mp):
                om = json.load(open(mp, encoding="utf-8"))
                if om.get("fingerprint") == fp or (meta.get("doi") and om.get("doi") == meta.get("doi")):
                    raise SystemExit(f"Duplicate of existing book '{other}'.")
    if os.path.exists(bdir) and not a.force:
        raise SystemExit(f"{bdir} exists; pass --force to re-import.")

    log = []
    ext = os.path.splitext(a.source)[1].lower()
    if os.path.isdir(a.source) or ext in (".html", ".htm", ".xhtml"):
        sections, cover, stats = extract_html(a.source, meta, log)
    elif ext == ".pdf":
        sections, cover, stats = extract_pdf(a.source, meta, log)
    elif ext == ".epub":
        sections, cover, stats = extract_epub(a.source, meta, log)
    elif ext == ".docx":
        sections, cover, stats = extract_docx(a.source, meta, log)
    elif ext == ".txt":
        sections, cover, stats = extract_txt(a.source, meta, log)
    else:
        raise SystemExit(f"Unsupported file type: {ext}")

    sections = [s for s in sections if words(strip_tags(s["html"])) >= 5]
    if not sections:
        raise SystemExit("No readable text extracted (scanned document without OCR?).")
    # Fold title pages / dedications (< 60 words) into the following section.
    merged = []
    carry = ""
    for s_ in sections:
        if words(strip_tags(s_["html"])) < 60 and len(sections) > 1:
            carry += s_["html"] + "\n"
            continue
        if carry:
            s_ = dict(s_, html=carry + s_["html"])
            carry = ""
        merged.append(s_)
    if carry and merged:
        merged[-1]["html"] += "\n" + carry
    sections = split_large(merged or sections, a.max_words)

    # Completeness: extracted words vs words found in source.
    out_words = sum(words(strip_tags(s["html"])) for s in sections)
    src_words = stats.get("source_words") or out_words
    ratio = out_words / src_words if src_words else 1
    if ratio < 0.85:
        log.append(f"WARNING: only {ratio:.0%} of source words kept.")

    if os.path.exists(bdir):
        shutil.rmtree(bdir)
    os.makedirs(os.path.join(bdir, "chapters"))
    chapters = []
    for i, s in enumerate(sections, 1):
        fn = f"{i:03d}.html"
        with open(os.path.join(bdir, "chapters", fn), "w", encoding="utf-8") as f:
            f.write(wrap_chapter(s["title"], s["html"], meta["lang"], meta, i, len(sections)))
        chapters.append({"n": i, "title": s["title"][:200], "file": fn,
                         "words": words(strip_tags(s["html"]))})

    os.makedirs(os.path.join(root, "covers"), exist_ok=True)
    has_cover = save_cover(cover, meta, os.path.join(root, "covers", f"{book_id}.jpg"), log)

    md = {k: v for k, v in meta.items() if k not in ("toc", "cover")}
    md.update({
        "id": book_id,
        "cover": f"covers/{book_id}.jpg",
        "coverGenerated": has_cover == "generated",
        "chapters": chapters,
        "wordCount": out_words,
        "fingerprint": fp,
        "contentHash": hashlib.sha1("".join(s["html"] for s in sections).encode()).hexdigest(),
        "qa": {"sourceWords": src_words, "keptRatio": round(ratio, 3), "log": log, **{
            k: v for k, v in stats.items() if k != "source_words"}},
    })
    with open(os.path.join(bdir, "metadata.json"), "w", encoding="utf-8") as f:
        json.dump(md, f, ensure_ascii=False, indent=1)
    print(json.dumps({"id": book_id, "chapters": len(chapters), "words": out_words,
                      "keptRatio": round(ratio, 3), "cover": has_cover, "log": log}, ensure_ascii=False))


if __name__ == "__main__":
    main()
