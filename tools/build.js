#!/usr/bin/env node
/**
 * Catalog updater + plugin builder.
 *   node tools/build.js [--site https://host/path/] [--version 1.0.1]
 * - scans books/{id}/metadata.json -> catalog/books.json (public library only)
 * - writes plugins/academic-library.js with SITE/VERSION filled in
 * - writes plugins.min.json (LNReader repository manifest)
 * - writes catalog/stats.json (counts by type/lang)
 */
const fs = require('fs');
const path = require('path');
const ROOT = path.resolve(__dirname, '..');
const cfgPath = path.join(ROOT, 'config.json');
const cfg = JSON.parse(fs.readFileSync(cfgPath, 'utf8'));
const args = process.argv.slice(2);
const arg = k => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : undefined; };
if (arg('--site')) cfg.site = arg('--site');
if (arg('--version')) cfg.version = arg('--version');
if (!/\/$/.test(cfg.site)) cfg.site += '/';
fs.writeFileSync(cfgPath, JSON.stringify(cfg, null, 2) + '\n');

const booksDir = path.join(ROOT, 'books');
const items = [];
const problems = [];
for (const id of fs.existsSync(booksDir) ? fs.readdirSync(booksDir).sort() : []) {
  const mp = path.join(booksDir, id, 'metadata.json');
  if (!fs.existsSync(mp)) continue;
  const m = JSON.parse(fs.readFileSync(mp, 'utf8'));
  if (m.excluded) continue;
  // live = free-to-read on OpenEdition but not openly licensed; off unless --include-live
  if (m.mode === 'live' && !args.includes('--include-live')) continue;
  const missing = (m.chapters || []).filter(c => m.mode === 'live' ? !/^https:\/\//.test(c.url || '') : !fs.existsSync(path.join(booksDir, id, 'chapters', c.file)));
  if (!m.chapters || !m.chapters.length || missing.length) {
    problems.push(`${id}: ${missing.length} missing chapter files`);
    continue;
  }
  const stat = fs.statSync(mp);
  items.push({
    id: m.id || id,
    title: m.title,
    author: m.author,
    year: m.year || null,
    type: m.type || 'book',
    lang: m.lang || 'fr',
    subjects: m.subjects || [],
    keywords: m.keywords || '',
    publisher: m.publisher || '',
    license: m.license,
    relevance: m.relevance || 0,
    added: m.added || stat.mtime.toISOString().slice(0, 10),
    cover: m.cover || null,
    chapters: m.chapters.length,
    mode: m.mode || 'hosted',
  });
}
fs.mkdirSync(path.join(ROOT, 'catalog'), { recursive: true });
fs.writeFileSync(path.join(ROOT, 'catalog/books.json'), JSON.stringify({
  name: cfg.name, updated: new Date().toISOString(), count: items.length, items,
}));
const count = (k) => items.reduce((a, b) => (a[b[k]] = (a[b[k]] || 0) + 1, a), {});
fs.writeFileSync(path.join(ROOT, 'catalog/stats.json'), JSON.stringify({
  total: items.length, byType: count('type'), byLang: count('lang'),
  chapters: items.reduce((a, b) => a + b.chapters, 0), problems,
}, null, 2));

let src = fs.readFileSync(path.join(ROOT, 'src/academic-library.js'), 'utf8');
src = src.replace("'__SITE__'", JSON.stringify(cfg.site)).replace("'__VERSION__'", JSON.stringify(cfg.version));
fs.mkdirSync(path.join(ROOT, 'plugins'), { recursive: true });
fs.writeFileSync(path.join(ROOT, 'plugins/academic-library.js'), src);

const manifest = [{
  id: cfg.pluginId,
  name: cfg.name,
  site: cfg.site,
  lang: cfg.lang,
  version: cfg.version,
  url: cfg.site + 'plugins/academic-library.js',
  iconUrl: cfg.site + 'static/icon.png',
}];
fs.writeFileSync(path.join(ROOT, 'plugins.min.json'), JSON.stringify(manifest));
fs.writeFileSync(path.join(ROOT, '.nojekyll'), '');
console.log(`catalog: ${items.length} items; problems: ${problems.length}`);
problems.forEach(p => console.log('  ! ' + p));
console.log(`manifest -> ${manifest[0].url}`);
