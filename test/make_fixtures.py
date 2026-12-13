"""Builds SYNTHETIC test documents (not real books) to exercise every importer path."""
import os, json, random
import fitz, docx
from ebooklib import epub
D = os.path.join(os.path.dirname(__file__), "fixtures"); os.makedirs(D, exist_ok=True)
random.seed(1)
FR = "Le public du cinéma marocain réagit différemment selon les contextes de réception, les critiques français soulignant l'audace esthétique tandis que la presse nationale débat de la représentation."
AR = "تختلف استقبالات الجمهور للسينما المغربية بين فرنسا والمغرب، إذ يركز النقاد على الجماليات بينما يناقش الإعلام مسألة التمثيل والرقابة."
def paras(base, n): return [f"{base} (§{i+1})" for i in range(n)]
# TXT fr + ar
open(f"{D}/fr.txt","w").write("\n\n".join(["Introduction", *paras(FR,30), "Chapitre 1 Les publics", *paras(FR,60), "Chapitre 2 La critique", *paras(FR,60), "Conclusion", *paras(FR,20)]))
open(f"{D}/ar.txt","w").write("\n\n".join(["مقدمة", *paras(AR,30), "الفصل الأول الجمهور", *paras(AR,60), "خاتمة", *paras(AR,20)]))
# PDF with running header/footer, page numbers, outline, footnotes
doc = fitz.open()
toc = []
for ch in range(3):
    for k in range(4):
        pg = doc.new_page(); n = doc.page_count
        if k == 0: toc.append([1, f"Chapitre {ch+1}. Réception critique", n])
        pg.insert_text((72, 40), "Revue de sociologie du cinéma — test", fontsize=8)
        y = 90
        for i in range(13):
            pg.insert_textbox(fitz.Rect(72, y, 540, y+48), f"{FR} [{ch}.{k}.{i}]", fontsize=8); y += 48
        pg.insert_text((72, 780), f"{n} " + random.choice(["Voir Bourdieu, La Distinction", "Cf. Jauss, Pour une esthétique de la réception", "Voir Ethis, Sociologie du cinéma et de ses publics"]) + f", p. {n*3}.", fontsize=7)
        pg.insert_text((300, 820), str(n), fontsize=8)
doc.set_toc(toc); doc.save(f"{D}/book.pdf")
# EPUB
b = epub.EpubBook(); b.set_identifier("test"); b.set_title("Test EPUB"); b.set_language("fr"); b.add_author("Test")
chs = []
for i in range(3):
    c = epub.EpubHtml(title=f"Partie {i+1}", file_name=f"c{i}.xhtml", lang="fr")
    c.content = f"<h1>Partie {i+1}</h1>" + "".join(f"<p>{t}<sup><a href='#n{i}'>{i}</a></sup></p>" for t in paras(FR, 40)) + f"<aside id='n{i}'><p>{i}. Note.</p></aside>"
    b.add_item(c); chs.append(c)
b.toc = chs; b.spine = chs; b.add_item(epub.EpubNcx()); b.add_item(epub.EpubNav())
epub.write_epub(f"{D}/book.epub", b)
# DOCX
d = docx.Document()
for i in range(2):
    d.add_heading(f"Section {i+1} : entretiens de terrain", 1)
    for t in paras(FR, 40): d.add_paragraph(t)
d.save(f"{D}/book.docx")
for name, lang, title in [("fr","fr","Test TXT français"),("ar","ar","اختبار النص العربي"),("pdf","fr","Test PDF"),("epub","fr","Test EPUB"),("docx","fr","Test DOCX")]:
    json.dump({"title": title, "author": "Fixture Test", "year": 2024, "lang": lang, "type": "book",
               "license": "CC BY 4.0", "source": "synthetic test fixture", "subjects": ["Test"], "relevance": 1},
              open(f"{D}/{name}.meta.json","w"), ensure_ascii=False)
print("ok")
