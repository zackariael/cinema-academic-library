#!/usr/bin/env python3
"""
Verify and fetch candidates found by tools/discover.py.

For every selected candidate it opens the ACTUAL source page and records the
licence and access status shown there. Then:

  * Open licence (Creative Commons, public domain, Licence Ouverte)
      -> full text downloaded and imported with tools/import_book.py
         (hosted copy: books/{id}/chapters/NNN.html)
  * Free-to-read on OpenEdition but not openly licensed
    ("Licence OpenEdition Books", "Tous droits réservés" with open access)
      -> NOT copied. metadata.json lists the chapters with their OpenEdition
         URLs ("mode": "live"); the plugin fetches each chapter from
         OpenEdition on demand, like a browser, and shows it in the reader.
  * Restricted, paywalled, no full text, or unreachable host
      -> inventory/references.csv with the reason.

  python3 tools/fetch_sources.py [--root .] [--limit N] [--min-score 3] [--only openedition|hal]
"""
import argparse, csv, hashlib, html, json, os, re, subprocess, sys, time, urllib.parse, urllib.request

UA = "CinemaAcademicLibrary/1.0 (open-access research importer; respects robots.txt)"
OPEN_RE = re.compile(r"(creativecommons\.org|cc[ -]?by|cc0|public ?domain|domaine public|licence ouverte|etalab)", re.I)
ROOT = "."
LAST = {"t": 0.0}

# --------------------------------------------------------------- relevance
STRONG = ["maroc", "marocain", "morocc", "maghreb", "algéri", "tunisi", "arabe", "arab cinema", "afrique", "africa",
          "réception", "reception", "public", "spectat", "audience", "critique", "critic", "festival", "cannes",
          "censure", "censor", "controvers", "postcolonial", "transnational", "migra", "diaspora", "genre", "gender",
          "femme", "women", "sociolog", "cinéphil", "cinephil", "salle", "exploitation", "distribution", "ayouch",
          "touzani", "much loved", "sémiolog", "semiot", "réception", "orientalis", "banlieue", "beur", "islam",
          "représentation", "representation", "culture", "cultural", "médiation", "pratiques culturelles"]
FILM = ["cinéma", "cinema", "film", "movie", "écran", "screen", "télévision", "television", "audiovisuel", "documentaire"]
AUTH = ["bourdieu", "leveratto", "jullier", "ethis", "esquenazi", "gimello", "amiot", "odin", "aumont", "chion",
        "metz", "morin", "heinich", "lahire", "becker", "hall", "staiger", "rancière", "jauss", "iser", "mulvey",
        "hooks", "said", "bhabha", "valck", "gray", "elsaesser", "berghahn", "higbee", "florence martin", "bahmad",
        "armes", "dwyer", "orlando", "shafik", "pisters", "naficy", "passeron", "darré", "pasquier", "sorlin"]


def score(c):
    t = (c.get("title") or "").lower()
    au = " ".join(c.get("authors") or []).lower()
    s = 0
    film = any(k in t for k in FILM)
    s += 3 if film else 0
    s += sum(2 for k in set(STRONG) if k in t)
    s += 4 if any(re.search(r"\b" + re.escape(k), au) for k in AUTH) else 0
    s += min(len(set(c.get("queries") or [])), 5)
    if c.get("year") and c["year"] >= 2000:
        s += 1
    return s


# --------------------------------------------------------------- HTTP
def fetch(url, binary=False, cache=True, delay=1.0):
    os.makedirs(os.path.join(ROOT, "sources", "cache"), exist_ok=True)
    cp = os.path.join(ROOT, "sources", "cache", hashlib.sha1(url.encode()).hexdigest() + (".bin" if binary else ".html"))
    if cache and os.path.exists(cp):
        data = open(cp, "rb").read()
        return data if binary else data.decode("utf-8", "replace")
    wait = LAST["t"] + delay - time.time()
    if wait > 0:
        time.sleep(wait)
    err = None
    for i in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "fr,en;q=0.8"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read()
                final = r.geturl()
            LAST["t"] = time.time()
            if cache:
                open(cp, "wb").write(data)
            if not binary and final != url:
                open(cp + ".url", "w").write(final)
            return data if binary else data.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            LAST["t"] = time.time()
            if e.code in (403, 404, 410):
                raise
            err = e
        except Exception as e:
            err = e
        time.sleep(3 * (i + 1))
    raise err


# --------------------------------------------------------------- HTML helpers
def metas(h):
    out = {}
    for m in re.finditer(r'<meta\s+(?:name|property)="([^"]+)"[^>]*?content="([^"]*)"', h):
        out.setdefault(m.group(1), []).append(html.unescape(m.group(2)).strip())
    return out


def div_by_id(h, did):
    m = re.search(r'<div[^>]*\bid="%s"[^>]*>' % re.escape(did), h)
    if not m:
        return ""
    depth, i = 1, m.end()
    tag = re.compile(r"<(/?)div\b[^>]*>", re.I)
    while depth:
        t = tag.search(h, i)
        if not t:
            return h[m.end():]
        depth += -1 if t.group(1) else 1
        i = t.end()
    return h[m.end():t.start()]


def words_of(fragment):
    return len(re.sub(r"<[^>]+>", " ", html.unescape(fragment)).split())


def oe_chapter_body(h):
    """Same selection as the plugin: full text + bibliography + appendix + notes."""
    parts = []
    for ids in (("anchor-fulltext", "text"), ("anchor-bibliography", "bibliography"),
                ("anchor-appendix", "appendix"), ("anchor-footnotes", "notes")):
        for d in ids:
            frag = div_by_id(h, d)
            if frag.strip():
                parts.append((d, frag))
                break
    return parts


def oe_licence(h, m):
    rights = (m.get("DC.rights") or [""])[0]
    cc = re.search(r'https?://creativecommons\.org/(licenses|publicdomain)/[a-z\-]+/[0-9.]+/?', h)
    if rights and "creativecommons" in rights:
        return cc_label(rights), rights
    if cc:
        return cc_label(cc.group(0)), cc.group(0)
    if "Licence OpenEdition Books" in h:
        return "Licence OpenEdition Books (lecture libre sur OpenEdition)", "https://www.openedition.org/12554"
    if rights:
        return rights, ""
    if re.search(r"Tous droits réservés", h):
        return "Tous droits réservés (accès libre sur OpenEdition)", ""
    return "", ""


def cc_label(url):
    m = re.search(r"/(licenses|publicdomain)/([a-z\-]+)/([0-9.]+)", url)
    if not m:
        return url
    if m.group(1) == "publicdomain":
        return "CC0 / Public domain"
    return "CC " + m.group(2).upper().replace("-", "-") + " " + m.group(3)


def oe_access(h):
    m = re.search(r'freemium__title">\s*([^<]+)', h)
    return (m.group(1).strip() if m else "").lower()


# --------------------------------------------------------------- outputs
def slugify(s, n=60):
    import unicodedata
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:n].strip("-")


def book_id(meta):
    last = (meta["author"].split(",")[0].strip().split(" ") or ["x"])[-1]
    return slugify(f"{last}-{meta.get('year') or ''}-{meta['title']}")


INV_COLS = ["title", "author", "year", "type", "lang", "publisher", "doi_or_url", "reason_not_included"]


def inventory_add(c, reason):
    p = os.path.join(ROOT, "inventory", "references.csv")
    rows = []
    if os.path.exists(p):
        rows = list(csv.DictReader(open(p, encoding="utf-8")))
    key = c.get("url") or c.get("doi") or ""
    rows = [r for r in rows if r["doi_or_url"] != key]
    rows.append({"title": c.get("title") or "", "author": "; ".join(c.get("authors") or []),
                 "year": c.get("year") or "", "type": c.get("type") or "", "lang": c.get("lang") or "",
                 "publisher": c.get("publisher") or "", "doi_or_url": key, "reason_not_included": reason})
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=INV_COLS)
        w.writeheader()
        w.writerows(rows)


def existing_keys():
    keys = set()
    bd = os.path.join(ROOT, "books")
    for b in os.listdir(bd) if os.path.isdir(bd) else []:
        mp = os.path.join(bd, b, "metadata.json")
        if os.path.exists(mp):
            m = json.load(open(mp, encoding="utf-8"))
            for k in ("source", "doi", "fingerprint"):
                if m.get(k):
                    keys.add(str(m[k]).lower())
    return keys


def clean_title(t):
    return re.sub(r"\s+", " ", html.unescape(t or "")).strip()


def subjects_for(text):
    t = text.lower()
    table = [("Cinéma marocain", ["maroc", "morocc"]), ("Cinéma maghrébin", ["maghreb", "algér", "tunis", "algeri"]),
             ("Cinéma arabe", ["arab"]), ("Cinéma africain", ["afriq", "africa"]),
             ("Réception / publics", ["réception", "reception", "public", "spectat", "audience"]),
             ("Critique", ["critique", "critic"]), ("Festivals", ["festival", "cannes"]),
             ("Postcolonial", ["postcolon", "colonial"]), ("Genre / femmes", ["femme", "women", "genre", "gender"]),
             ("Censure / controverses", ["censur", "controvers"]), ("Sociologie", ["sociolog"]),
             ("Transnational / migrations", ["transnation", "migra", "diaspora", "exil"]),
             ("Théorie / analyse filmique", ["théorie", "theory", "analyse", "sémio", "semio", "esthét"])]
    return [name for name, keys in table if any(k in t for k in keys)] or ["Cinéma"]


# --------------------------------------------------------------- OpenEdition
def oe_url(c):
    u = c.get("url") or ""
    if "openedition.org" in u:
        return u.replace("http://", "https://")
    doi = (c.get("doi") or "").lower()
    m = re.search(r"10\.4000/books\.([a-z0-9]+)\.(\d+)", doi)
    if m:
        return f"https://books.openedition.org/{m.group(1)}/{m.group(2)}"
    return None


def process_openedition_book(c, url, log):
    h = fetch(url)
    m = metas(h)
    title = clean_title((m.get("citation_title") or m.get("DC.title") or [c["title"]])[0])
    authors = m.get("citation_author") or [a for a in (m.get("author") or [])] or c.get("authors") or []
    if not authors:
        # collective books: directors are listed as "author" with role; fall back to candidate
        authors = c.get("authors") or ["Collectif"]
    year = None
    d = (m.get("citation_publication_date") or [""])[0]
    if re.match(r"\d{4}", d):
        year = int(d[:4])
    publisher = (m.get("citation_publisher") or [""])[0].rstrip(";")
    lang = (m.get("citation_language") or m.get("DC.language") or [c.get("lang") or "fr"])[0][:2]
    lic, lic_url = oe_licence(h, m)
    access = oe_access(h)
    parts = [p for p in (m.get("DC.relation.hasPart") or []) if p.rstrip("/") != url.rstrip("/")]
    cover = (m.get("og:image") or m.get("thumbnail") or [""])[0]
    if cover.startswith("/"):
        cover = "https://books.openedition.org" + re.sub(r"/download/\d+$", "/download/600", cover)
    summary = clean_title((m.get("description") or [""])[0])
    base = dict(c, title=title, authors=authors, year=year, publisher=publisher, url=url)
    if "restreint" in access or "restricted" in access:
        return inventory_add(base, f"OpenEdition: accès restreint ({access})"), "restricted"
    if not parts:
        return inventory_add(base, "OpenEdition: no chapter list on book page"), "nochapters"
    if not (OPEN_RE.search(lic or "") and "openedition books" not in (lic or "").lower()):
        # Not openly licensed: it can be read free on OpenEdition but not copied here.
        return inventory_add(base, f"Free to read on OpenEdition ({lic or access}); licence does not allow redistribution"), "oe-free"

    chapters, total = [], 0
    for pu in parts:
        try:
            ch = fetch(pu)
        except Exception as e:
            log.append(f"chapter fetch failed {pu}: {e}")
            continue
        cm = metas(ch)
        ct = clean_title((cm.get("citation_title") or cm.get("DC.title") or [""])[0])
        body = oe_chapter_body(ch)
        w = sum(words_of(f) for d, f in body if d not in ("anchor-footnotes", "notes"))
        if w < 40:
            continue  # cover page, index stub, or chapter without text (restricted)
        total += w
        chapters.append({"url": pu, "title": ct or f"Section {len(chapters)+1}", "words": w, "body": body})
    if len(chapters) == 0 or total < 3000:
        return inventory_add(base, f"OpenEdition: full text not readable online ({total} words found; {access or 'unknown access'})"), "notext"

    meta = {
        "title": title, "author": "; ".join(authors[:4]) + (" et al." if len(authors) > 4 else ""),
        "year": year, "lang": lang if lang in ("fr", "en", "ar") else "fr", "type": "book",
        "publisher": publisher, "source": url, "doi": (m.get("citation_doi") or [c.get("doi") or ""])[0],
        "license": lic or "Accès libre OpenEdition", "licenseUrl": lic_url, "access": access,
        "subjects": subjects_for(title + " " + " ".join(m.get("citation_keywords") or [])),
        "keywords": "; ".join(m.get("citation_keywords") or [])[:400],
        "relevance": min(100, score(dict(c, title=title, authors=authors)) * 6),
        "summary": summary[:2000], "isbn": (m.get("citation_isbn") or [""])[0],
    }
    return finish_oe(meta, chapters, cover, log)


def process_openedition_article(c, url, log):
    h = fetch(url)
    m = metas(h)
    title = clean_title((m.get("citation_title") or m.get("DC.title") or [c["title"]])[0])
    authors = m.get("DC.creator") or m.get("citation_authors") or c.get("authors") or []
    authors = [" ".join(reversed([x.strip() for x in a.split(",", 1)])) if "," in a else a for a in authors]
    d = (m.get("DC.date") or m.get("citation_publication_date") or [""])[0]
    year = int(d[:4]) if re.match(r"\d{4}", d) else c.get("year")
    lic, lic_url = oe_licence(h, m)
    journal = (m.get("citation_journal_title") or [""])[0]
    body = oe_chapter_body(h)
    w = sum(words_of(f) for dd, f in body if dd not in ("notes", "anchor-footnotes"))
    base = dict(c, title=title, authors=authors, year=year, publisher=journal, url=url)
    if w < 400:
        return inventory_add(base, f"OpenEdition Journals: full text not readable online ({w} words)"), "notext"
    lang = (m.get("DC.language") or [c.get("lang") or "fr"])[0][:2]
    meta = {
        "title": title, "author": "; ".join(authors[:4]) or "Anonyme", "year": year,
        "lang": lang if lang in ("fr", "en", "ar") else "fr", "type": "article",
        "publisher": journal + (" — " + (m.get("DC.relation.isPartOf") or [""])[0] if m.get("DC.relation.isPartOf") else ""),
        "source": url, "doi": c.get("doi") or "", "license": lic or "Accès libre OpenEdition Journals",
        "licenseUrl": lic_url, "subjects": subjects_for(title), "relevance": min(100, score(dict(c, title=title)) * 6),
        "summary": clean_title((m.get("DC.description") or [""])[0])[:2000],
        "keywords": "; ".join(m.get("citation_keywords") or [])[:400],
    }
    chapters = [{"url": url, "title": title, "words": w, "body": body}]
    return finish_oe(meta, chapters, None, log)


def strip_widgets(frag):
    from bs4 import BeautifulSoup
    from bs4 import Comment
    soup = BeautifulSoup(frag, "lxml")
    for c in soup.find_all(string=lambda x: isinstance(x, Comment)):
        c.extract()
    for sel in ["#widgets", "h2.section", "a.go-top", "a.facsimile", ".textIcon", ".textIconAccess",
                ".widget", "div.share", ".sidenotes", "button", ".anchor--toc__link", "h2.title--alt", "h1.title--alt"]:
        for t in soup.select(sel):
            t.decompose()
    body = soup.body or soup
    return "".join(str(c) for c in body.contents)


def body_to_html(body):
    body = [(d, strip_widgets(f)) for d, f in body]
    out = []
    for d, frag in body:
        if d in ("anchor-footnotes", "notes"):
            out.append('<h3 class="notes-title">Notes</h3><div class="note">' + frag + "</div>")
        elif d in ("anchor-bibliography", "bibliography"):
            out.append("<h3>Bibliographie</h3>" + frag)
        elif d in ("anchor-appendix", "appendix"):
            out.append("<h3>Annexe</h3>" + frag)
        else:
            out.append(frag)
    s = "\n".join(out)
    s = re.sub(r'<span class="paranumber"[^>]*>(\d+)</span>', r"<small>[§\1] </small>", s)
    return s


def finish_oe(meta, chapters, cover, log):
    meta["year"] = meta.get("year") or None
    bid = book_id(meta)
    bdir = os.path.join(ROOT, "books", bid)
    if OPEN_RE.search(meta["license"]) and "openedition books" not in meta["license"].lower():
        # Openly licensed: hosted copy through the standard importer.
        src = os.path.join(ROOT, "sources", "html", bid)
        os.makedirs(src, exist_ok=True)
        for f in os.listdir(src):
            os.remove(os.path.join(src, f))
        for i, ch in enumerate(chapters, 1):
            with open(os.path.join(src, f"{i:03d}.html"), "w", encoding="utf-8") as f:
                f.write(f"<h1>{html.escape(ch['title'])}</h1>\n" + body_to_html(ch["body"]))
        mp = os.path.join(ROOT, "sources", "html", bid + ".meta.json")
        json.dump(dict(meta, cover=cover) if cover else meta, open(mp, "w"), ensure_ascii=False, indent=1)
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "import_book.py"), src, "--meta", mp,
                            "--root", ROOT, "--id", bid, "--force"], capture_output=True, text=True)
        if r.returncode:
            log.append("import failed: " + (r.stderr or r.stdout)[-400:])
            return None, "importfail"
        md = json.load(open(os.path.join(bdir, "metadata.json"), encoding="utf-8"))
        md["mode"] = "hosted"
        json.dump(md, open(os.path.join(bdir, "metadata.json"), "w"), ensure_ascii=False, indent=1)
        return bid, "hosted"
    # Free to read but not openly licensed: link chapters to OpenEdition (no copy).
    os.makedirs(bdir, exist_ok=True)
    md = dict(meta)
    md.update({
        "id": bid, "mode": "live", "cover": cover or f"covers/{bid}.jpg", "coverGenerated": not cover,
        "chapters": [{"n": i, "title": ch["title"][:200], "url": ch["url"], "words": ch["words"]}
                     for i, ch in enumerate(chapters, 1)],
        "wordCount": sum(ch["words"] for ch in chapters),
        "fingerprint": slugify(meta["title"], 200) + "|" + slugify(meta["author"], 80),
        "qa": {"verified": time.strftime("%Y-%m-%d"), "chaptersWithText": len(chapters), "log": log},
    })
    if not cover:
        gen_cover(md, os.path.join(ROOT, "covers", f"{bid}.jpg"))
    json.dump(md, open(os.path.join(bdir, "metadata.json"), "w"), ensure_ascii=False, indent=1)
    return bid, "live"


def gen_cover(meta, dest):
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import import_book
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    import_book.save_cover(None, {"title": meta["title"], "author": meta["author"], "year": meta.get("year")}, dest, [])


# --------------------------------------------------------------- HAL
def process_hal(c, log):
    lic = c.get("oa_license") or ""
    if not OPEN_RE.search(lic):
        return inventory_add(c, "HAL: full text deposited without an open licence (HAL authorisation / copyright) — read it on HAL"), "notopen"
    pdf = c.get("pdf")
    host = urllib.parse.urlparse(pdf or "").netloc
    try:
        data = fetch(pdf, binary=True, delay=1.0) if pdf else None
    except Exception as e:
        if "403" not in str(e) and "Tunnel" not in str(e):
            raise
        return inventory_add(c, f"Open licence ({cc_label(lic)}) but file host {host} is not reachable from the build server yet"), "blockedhost"
    if not pdf:
        return inventory_add(c, "HAL: no file"), "nofile"
    if not data.startswith(b"%PDF"):
        return inventory_add(c, "HAL: file is not a PDF"), "notpdf"
    src = os.path.join(ROOT, "sources", "pdf")
    os.makedirs(src, exist_ok=True)
    authors = c.get("authors") or ["Anonyme"]
    meta = {"title": clean_title(c["title"]), "author": "; ".join(authors[:4]), "year": c.get("year"),
            "lang": (c.get("lang") or "fr")[:2] if (c.get("lang") or "fr")[:2] in ("fr", "en", "ar") else "fr",
            "type": "thesis" if c["type"].startswith("thesis") else ("book" if c["type"] == "book" else "article"),
            "halType": c.get("halType"), "source": c.get("url"), "license": cc_label(lic), "licenseUrl": lic,
            "subjects": subjects_for(c["title"] + " " + " ".join(c.get("keywords") or [])),
            "keywords": "; ".join(c.get("keywords") or [])[:400], "summary": c.get("summary") or "",
            "relevance": min(100, score(c) * 6), "publisher": "HAL"}
    bid = book_id(meta)
    fp = os.path.join(src, bid + ".pdf")
    open(fp, "wb").write(data)
    mp = os.path.join(src, bid + ".meta.json")
    json.dump(meta, open(mp, "w"), ensure_ascii=False, indent=1)
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "import_book.py"), fp, "--meta", mp,
                        "--root", ROOT, "--id", bid, "--force"], capture_output=True, text=True)
    if r.returncode:
        reason = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["?"]
        return inventory_add(c, "HAL PDF import failed: " + reason[0][:150]), "importfail"
    md_p = os.path.join(ROOT, "books", bid, "metadata.json")
    md = json.load(open(md_p, encoding="utf-8"))
    if md["qa"]["keptRatio"] < 0.85 or md["wordCount"] < 1500:
        import shutil
        shutil.rmtree(os.path.join(ROOT, "books", bid))
        return inventory_add(c, f"HAL PDF: extraction incomplete (kept {md['qa']['keptRatio']}, {md['wordCount']} words; scanned?)"), "incomplete"
    md["mode"] = "hosted"
    json.dump(md, open(md_p, "w"), ensure_ascii=False, indent=1)
    return bid, "hosted"


# --------------------------------------------------------------- main
def main():
    global ROOT
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--min-score", type=int, default=6)
    ap.add_argument("--only", choices=["openedition-books", "openedition-journals", "hal"])
    ap.add_argument("--types", default="book,article,thesis,thesis-master,chapter")
    a = ap.parse_args()
    ROOT = os.path.abspath(a.root)
    cands = json.load(open(os.path.join(ROOT, "sources", "candidates.json"), encoding="utf-8"))
    done_p = os.path.join(ROOT, "sources", "processed.json")
    done = json.load(open(done_p)) if os.path.exists(done_p) else {}
    have = existing_keys()
    types = set(a.types.split(","))

    queue = []
    for c in cands:
        if c["key"] in done or c.get("type") not in types:
            continue
        u = oe_url(c)
        kind = None
        if u and "books.openedition.org" in u and c["type"] in ("book", "chapter"):
            kind = "openedition-books"
            if c["type"] == "chapter":
                continue  # chapters are reached through their book
        elif u and "journals.openedition.org" in u:
            kind = "openedition-journals"
        elif c["origin"] == "hal":
            kind = "hal"
        if not kind or (a.only and kind != a.only):
            continue
        s = score(c)
        if s < a.min_score:
            continue
        queue.append((s, kind, u, c))
    queue.sort(key=lambda x: -x[0])
    print(f"{len(queue)} candidates queued; processing {min(a.limit, len(queue))}", file=sys.stderr)

    stats = {}
    for s, kind, u, c in queue[: a.limit]:
        if (u or "").lower() in have or (c.get("doi") or "").lower() in have:
            done[c["key"]] = "duplicate"
            continue
        log = []
        try:
            if kind == "openedition-books":
                res = process_openedition_book(c, u, log)
            elif kind == "openedition-journals":
                res = process_openedition_article(c, u, log)
            else:
                res = process_hal(c, log)
            bid, status = res if res else (None, "inventory")
        except urllib.error.HTTPError as e:
            inventory_add(c, f"Source returned HTTP {e.code}")
            bid, status = None, f"http{e.code}"
        except Exception as e:
            bid, status = None, "error"
            log.append(repr(e))
        done[c["key"]] = status
        stats[status] = stats.get(status, 0) + 1
        print(f"[{s:>2}] {status:<10} {bid or ''} | {(c.get('title') or '')[:70]} {'; '.join(log)[:200]}", file=sys.stderr, flush=True)
        json.dump(done, open(done_p, "w"), indent=0)
        if bid:
            have.add((u or c.get("url") or "").lower())
    print(json.dumps(stats), file=sys.stderr)


if __name__ == "__main__":
    main()
