#!/usr/bin/env python3
"""
Candidate discovery (metadata only) for the Cinema Academic Library.

Queries OpenAlex (open-access works) and the HAL API for the thesis topics and
priority authors, and writes sources/candidates.json. Nothing is downloaded
here and nothing enters the catalog: tools/fetch_sources.py verifies every
candidate on its actual source page (licence, access, full text) first.

  python3 tools/discover.py [--root .] [--per-query 200]
"""
import argparse, json, os, re, sys, time, urllib.parse, urllib.request

UA = "CinemaAcademicLibrary/1.0 (open-access research tool)"

TOPICS_FR = [
    "sociologie du cinéma", "publics du cinéma", "spectateurs cinéma", "réception des films",
    "réception critique cinéma", "critique cinématographique", "cinéphilie", "salles de cinéma",
    "festival de cinéma", "festival de Cannes", "distribution des films", "exploitation cinématographique",
    "cinéma marocain", "cinéma maghrébin", "cinéma algérien", "cinéma tunisien", "cinéma arabe",
    "cinéma africain", "cinéma postcolonial", "cinéma transnational", "cinéma et migration",
    "représentation des femmes cinéma", "genre et cinéma", "censure cinéma", "controverse film",
    "analyse filmique", "sémiologie du cinéma", "esthétique du cinéma", "théorie du cinéma",
    "sociologie de la culture", "sociologie de l'art", "pratiques culturelles", "médiation culturelle",
    "théorie de la réception", "esthétique de la réception", "sociologie de la réception",
    "cinéma documentaire", "cinéma français", "histoire du cinéma", "télévision publics",
    "études culturelles", "représentations sociales médias", "analyse du discours médiatique",
    "enquête de terrain entretiens", "méthodes qualitatives sociologie", "Nabil Ayouch",
    "Maroc film", "Much Loved", "cinéma beur", "banlieue cinéma", "Orientalisme cinéma",
]
TOPICS_EN = [
    "film audiences", "film reception", "film criticism", "film festivals", "Moroccan cinema",
    "Maghrebi cinema", "Arab cinema", "African cinema", "postcolonial cinema", "transnational cinema",
    "accented cinema", "women in Arab cinema", "gender and film", "film censorship", "cultural studies audiences",
    "reception theory", "film distribution exhibition", "cinema going", "film studies sociology",
    "world cinema", "North African film", "migrant cinema Europe", "film spectatorship",
]
AUTHORS = [
    "Bourdieu", "Leveratto", "Jullier", "Ethis", "Esquenazi", "Gimello-Mesplomb", "Amiot-Guillouet",
    "Roger Odin", "Jacques Aumont", "Michel Chion", "Christian Metz", "Edgar Morin cinéma",
    "Nathalie Heinich", "Bernard Lahire", "Howard Becker", "Stuart Hall", "Janet Staiger",
    "Rancière cinéma", "Jauss", "Wolfgang Iser", "Laura Mulvey", "Marijke de Valck", "Elsaesser",
    "Berghahn", "Will Higbee", "Florence Martin", "Jamal Bahmad", "Roy Armes", "Kevin Dwyer",
    "Valérie Orlando", "Viola Shafik", "Patricia Pisters", "Hamid Naficy",
]

REACHABLE = ("books.openedition.org", "journals.openedition.org", "hal.science",
             "archives-ouvertes.fr", "theses.hal.science", "www.persee.fr", "www.erudit.org",
             "id.erudit.org", "www.gutenberg.org", "www.openbookpublishers.com", "gallica.bnf.fr")


def get_json(url, tries=6):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                time.sleep(0.25)
                return json.load(r)
        except Exception as e:
            if i == tries - 1:
                print("  failed:", url[:120], e, file=sys.stderr)
                return None
            time.sleep(5 * (i + 1))


def oa_location(w):
    """Prefer a location on a host this environment can actually fetch."""
    locs = [w.get("best_oa_location") or {}] + (w.get("locations") or [])
    for l in locs:
        u = (l or {}).get("landing_page_url") or ""
        if any(h in u for h in REACHABLE):
            return l
    doi = (w.get("doi") or "").lower()
    if "10.4000/" in doi:
        return {"landing_page_url": doi, "license": (w.get("best_oa_location") or {}).get("license")}
    return None


def openalex(query, wtype, per_query):
    out, page = [], 1
    sel = "id,doi,display_name,publication_year,type,language,authorships,best_oa_location,locations"
    while len(out) < per_query:
        url = ("https://api.openalex.org/works?" + urllib.parse.urlencode({
            "search": query, "filter": f"type:{wtype},open_access.is_oa:true",
            "per_page": 100, "page": page, "select": sel}))
        d = get_json(url)
        if not d or not d.get("results"):
            break
        out += d["results"]
        if len(d["results"]) < 100:
            break
        page += 1
    return out[:per_query]


def hal(query, rows=200):
    fl = "docid,halId_s,uri_s,title_s,authFullName_s,producedDateY_i,docType_s,licence_s,fileMain_s,language_s,abstract_s,keyword_s"
    url = ("https://api.archives-ouvertes.fr/search/?" + urllib.parse.urlencode([
        ("q", query), ("fq", "submitType_s:file"), ("fq", "docType_s:(THESE OR OUV OR ART OR COUV OR HDR OR MEM)"),
        ("fl", fl), ("rows", rows), ("wt", "json")]))
    d = get_json(url)
    return (d or {}).get("response", {}).get("docs", [])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--per-query", type=int, default=200)
    a = ap.parse_args()
    cands = {}

    def add(key, rec):
        if key in cands:
            cands[key]["queries"].append(rec["queries"][0])
        else:
            cands[key] = rec

    queries = TOPICS_FR + TOPICS_EN + AUTHORS
    for qi, q in enumerate(queries):
        for wtype in ("book", "article", "dissertation", "book-chapter"):
            n = a.per_query if wtype in ("book", "dissertation") else a.per_query // 2
            for w in openalex(q, wtype, n):
                loc = oa_location(w)
                if not loc:
                    continue
                key = (w.get("doi") or w["id"]).lower()
                add(key, {
                    "key": key, "origin": "openalex", "openalex": w["id"], "doi": w.get("doi"),
                    "title": w.get("display_name"), "year": w.get("publication_year"),
                    "type": {"dissertation": "thesis", "book-chapter": "chapter"}.get(w["type"], w["type"]),
                    "lang": w.get("language"),
                    "authors": [x["author"]["display_name"] for x in (w.get("authorships") or [])][:6],
                    "url": loc.get("landing_page_url"), "pdf": loc.get("pdf_url"),
                    "oa_license": loc.get("license"), "queries": [q],
                })
        print(f"[{qi+1}/{len(queries)}] {q}: {len(cands)} candidates", file=sys.stderr)

    hal_q = ["cinéma", "film", "cinema", "spectateurs", "festival film", "Maroc cinéma", "réception film"]
    for q in hal_q:
        for x in hal(q, 500):
            lic = x.get("licence_s") or ""
            key = "hal:" + x["halId_s"]
            add(key, {
                "key": key, "origin": "hal", "doi": None, "title": (x.get("title_s") or [""])[0],
                "year": x.get("producedDateY_i"),
                "type": {"THESE": "thesis", "HDR": "thesis", "OUV": "book", "MEM": "thesis-master"}.get(x["docType_s"], "article"),
                "halType": x["docType_s"], "lang": (x.get("language_s") or ["fr"])[0],
                "authors": (x.get("authFullName_s") or [])[:6], "url": x.get("uri_s"),
                "pdf": x.get("fileMain_s"), "oa_license": lic,
                "summary": (x.get("abstract_s") or [""])[0][:1500], "keywords": x.get("keyword_s") or [],
                "queries": ["HAL " + q],
            })
        print(f"HAL {q}: {len(cands)} candidates", file=sys.stderr)

    os.makedirs(os.path.join(a.root, "sources"), exist_ok=True)
    out = os.path.join(a.root, "sources", "candidates.json")
    json.dump(sorted(cands.values(), key=lambda c: c["key"]), open(out, "w"), ensure_ascii=False, indent=1)
    print(f"wrote {out}: {len(cands)}", file=sys.stderr)


if __name__ == "__main__":
    main()
