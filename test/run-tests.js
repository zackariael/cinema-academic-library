#!/usr/bin/env node
/**
 * End-to-end test that mimics the LNReader app runtime.
 *
 *   node test/run-tests.js <plugins.min.json URL> [--all-chapters] [--report out.md]
 *
 * It does what the app does, in the same order:
 *  1. fetch the repository URL, res.json(), require an array   (pluginManager.fetchRepository)
 *  2. fetch plugin.url as text                                   (installPlugin)
 *  3. Function('require','module', 'const exports = module.exports = {}; CODE; return exports.default')
 *     with a require() exposing the same package names as the app (initPlugin)
 *  4. call popularNovels / searchNovels / parseNovel / parseChapter
 * fetchApi mirrors the app helper: default headers + Android user agent.
 */
const fs = require('fs');

const UA = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36';
const argv = process.argv.slice(2);
const REPO = argv.find(a => /^https?:/.test(a));
const ALL = argv.includes('--all-chapters');
const reportPath = argv.includes('--report') ? argv[argv.indexOf('--report') + 1] : null;
if (!REPO) { console.error('usage: run-tests.js <plugins.min.json URL>'); process.exit(2); }

function makeInit(init) {
  const defaults = { Connection: 'keep-alive', Accept: '*/*', 'Accept-Language': '*', 'Sec-Fetch-Mode': 'cors',
    'Accept-Encoding': 'gzip, deflate', 'Cache-Control': 'max-age=0', 'User-Agent': UA };
  init = init || {};
  init.headers = Object.assign({}, defaults, init.headers || {});
  return init;
}
let requestCount = 0;
const fetchApi = (url, init) => { requestCount++; return fetch(url, makeInit(init)); };
const fetchText = async (url, init) => { try { const r = await fetchApi(url, init); if (!r.ok) throw 0; return await r.text(); } catch { return ''; } };
const packages = {
  '@libs/fetch': { fetchApi, fetchText, fetchProto: () => { throw new Error('n/a'); } },
  '@libs/novelStatus': { NovelStatus: { Unknown: 'Unknown', Ongoing: 'Ongoing', Completed: 'Completed' } },
  '@libs/filterInputs': { FilterTypes: { TextInput: 'Text', Picker: 'Picker', CheckboxGroup: 'Checkbox', Switch: 'Switch', ExcludableCheckboxGroup: 'XCheckbox' } },
  '@libs/isAbsoluteUrl': { isUrlAbsolute: u => /^https?:\/\//.test(u) },
};
function initPlugin(rawCode) {
  return Function('require', 'module', `const exports = module.exports = {};\n      ${rawCode};\n      return exports.default`)(n => packages[n], {});
}

const results = { pass: 0, fail: 0, failures: [], books: [] };
function check(cond, label) {
  if (cond) results.pass++; else { results.fail++; results.failures.push(label); console.log('  ✗ ' + label); }
  return cond;
}
const textOf = h => h.replace(/<[^>]+>/g, ' ').replace(/&[a-z#0-9]+;/gi, ' ').replace(/\s+/g, ' ').trim();

(async () => {
  const t0 = Date.now();
  console.log('Repository:', REPO);
  const repoRes = await fetch(REPO);
  check(repoRes.ok, `repository HTTP ${repoRes.status}`);
  check(!repoRes.redirected, 'repository URL is not a redirect');
  const ctype = repoRes.headers.get('content-type') || '';
  check(/json|text\/plain/.test(ctype), `repository content-type is JSON (${ctype})`);
  const list = await repoRes.json();
  check(Array.isArray(list) && list.length > 0, 'repository is a non-empty array');
  const item = list[0];
  for (const k of ['id', 'name', 'site', 'lang', 'version', 'url', 'iconUrl']) check(item[k], `manifest field ${k}`);
  check(/^\d+\.\d+\.\d+$/.test(item.version), 'version is semver');
  const icon = await fetch(item.iconUrl);
  check(icon.ok && /image/.test(icon.headers.get('content-type') || ''), 'icon loads as image');

  const code = await (await fetch(item.url, { headers: { pragma: 'no-cache', 'cache-control': 'no-cache' } })).text();
  check(code.length < 200000, `plugin is lightweight (${code.length} bytes)`);
  let plugin;
  try { plugin = initPlugin(code); } catch (e) { check(false, 'plugin init threw: ' + e.message); }
  if (!check(plugin && plugin.id === item.id, 'plugin initialises and id matches manifest')) return finish();
  check(plugin.version === item.version, 'plugin version matches manifest');
  for (const f of ['popularNovels', 'searchNovels', 'parseNovel', 'parseChapter']) check(typeof plugin[f] === 'function', `implements ${f}`);

  const opts = { showLatestNovels: false, filters: plugin.filters ? Object.fromEntries(Object.entries(plugin.filters).map(([k, v]) => [k, { type: v.type, value: v.value }])) : undefined };
  const p1 = await plugin.popularNovels(1, opts);
  check(p1.length > 0, `popularNovels page 1 returns items (${p1.length})`);
  const p2 = await plugin.popularNovels(2, opts);
  check(!p2.length || p2[0].path !== p1[0].path, 'page 2 differs from page 1');
  const latest = await plugin.popularNovels(1, Object.assign({}, opts, { showLatestNovels: true }));
  check(latest.length > 0, 'latest novels works');
  const all = [];
  for (let pg = 1; pg < 200; pg++) { const r = await plugin.popularNovels(pg, opts); if (!r.length) break; all.push(...r); }
  check(new Set(all.map(x => x.path)).size === all.length, `pagination has no duplicates (${all.length} total)`);

  for (const n of all) {
    const book = { path: n.path, name: n.name, ok: true, chapters: 0, tested: [] };
    try {
      const cov = await fetch(n.cover, { method: 'GET' });
      const ct = cov.headers.get('content-type') || '';
      if (!check(cov.ok && /image/.test(ct), `${n.path}: cover loads (${cov.status} ${ct})`)) book.ok = false;
      const s = await plugin.searchNovels(n.name.split(/\s+/).slice(0, 3).join(' '), 1);
      if (!check(s.some(x => x.path === n.path), `${n.path}: findable by title search`)) book.ok = false;
      const novel = await plugin.parseNovel(n.path);
      book.chapters = novel.chapters.length;
      if (!check(novel.chapters.length > 0, `${n.path}: has chapters`)) { book.ok = false; continue; }
      const nums = novel.chapters.map(c => c.chapterNumber);
      check(nums.every((v, i) => i === 0 || v > nums[i - 1]), `${n.path}: chapters are ordered`);
      check(new Set(novel.chapters.map(c => c.path)).size === novel.chapters.length, `${n.path}: chapter paths unique (offline downloads key on path)`);
      const idx = ALL ? novel.chapters.map((_, i) => i) : [...new Set([0, Math.floor(novel.chapters.length / 2), novel.chapters.length - 1])];
      for (const i of idx) {
        const ch = novel.chapters[i];
        const html = await plugin.parseChapter(ch.path);
        const txt = textOf(html);
        const ok = check(txt.length > 200, `${n.path} ch${i + 1}: not empty (${txt.length} chars)`)
          & check(!/<html|<!doctype/i.test(html.slice(0, 500)), `${n.path} ch${i + 1}: not an HTML error page`)
          & check(!/�|Ã©|Ã¨|Ã |Ø§Ù/.test(html), `${n.path} ch${i + 1}: encoding clean (no mojibake)`);
        book.tested.push({ n: i + 1, chars: txt.length, ok: !!ok });
        if (!ok) book.ok = false;
      }
    } catch (e) { check(false, `${n.path}: threw ${e.message}`); book.ok = false; }
    results.books.push(book);
  }

  // Encoding probes
  const fr = await plugin.searchNovels('cinéma', 1), fr2 = await plugin.searchNovels('cinema', 1);
  check(fr.length === fr2.length, 'accent-insensitive search (cinéma == cinema)');

  // Error handling: unknown book must reject with a clear message, not hang.
  const tErr = Date.now();
  try { await plugin.parseNovel('books/__does-not-exist__'); check(false, 'missing book rejects'); }
  catch (e) { check(/HTTP 404|not found/i.test(e.message), `missing book gives explicit error: "${e.message}"`); }
  check(Date.now() - tErr < 30000, 'error returned without hanging');
  finish();

  function finish() {
    const secs = ((Date.now() - t0) / 1000).toFixed(1);
    const okBooks = results.books.filter(b => b.ok);
    const lines = [
      `# Test report`, ``, `Repository: ${REPO}`, `Date: ${new Date().toISOString()}`, `Runtime: Node ${process.version} emulating LNReader initPlugin/fetchApi`, ``,
      `Checks passed: ${results.pass}, failed: ${results.fail}. Requests: ${requestCount}. Time: ${secs}s.`,
      `Books fully OK: ${okBooks.length}/${results.books.length}. Chapters tested: ${results.books.reduce((a, b) => a + b.tested.length, 0)}.`, ``,
      `| Book | Chapters | Tested (n:chars) | OK |`, `|---|---|---|---|`,
      ...results.books.map(b => `| ${b.name.replace(/\|/g, '/')} | ${b.chapters} | ${b.tested.map(t => t.n + ':' + t.chars).join(', ')} | ${b.ok ? '✓' : '✗'} |`),
      ``, results.failures.length ? '## Failures\n' + results.failures.map(f => '- ' + f).join('\n') : 'No failures.',
    ];
    if (reportPath) fs.writeFileSync(reportPath, lines.join('\n') + '\n');
    console.log(lines.slice(0, 8).join('\n'));
    process.exit(results.fail ? 1 : 0);
  }
})().catch(e => { console.error('FATAL', e); process.exit(1); });
