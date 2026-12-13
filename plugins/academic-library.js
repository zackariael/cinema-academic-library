/*
 * Cinema Academic Library — LNReader plugin
 *
 * Format: CommonJS, ES5-safe syntax (no async/await, no spread, no optional
 * chaining) so it runs in the app's Hermes runtime exactly like plugins
 * compiled by the official lnreader-plugins toolchain (target ES5).
 *
 * The app loads it with:
 *   Function('require','module',
 *     'const exports = module.exports = {}; ' + code + '; return exports.default')
 * so this file must NOT declare a variable named `exports` or `module`.
 *
 * Content is NOT embedded: the plugin fetches
 *   catalog/books.json                 (list, cached in memory)
 *   books/{id}/metadata.json           (table of contents)
 *   books/{id}/chapters/NNN.html       (one reading section)
 * from SITE. Novel path = "books/{id}", chapter path = "books/{id}/chapters/NNN.html".
 *
 * __SITE__ and __VERSION__ are replaced by tools/build.js.
 */
var fetchLib = require('@libs/fetch');

var SITE = "https://zackariael.github.io/cinema-academic-library/"; // e.g. https://user.github.io/cinema-academic-library/
var VERSION = "1.1.0";
var PAGE_SIZE = 24;
var TIMEOUT_MS = 15000;
var RETRIES = 1;
var CATALOG_TTL_MS = 10 * 60 * 1000;

var catalogCache = null;
var catalogTime = 0;
var metaCache = {};

function absolute(path) {
  if (/^https?:\/\//i.test(path)) return path;
  return SITE + String(path).replace(/^\/+/, '');
}

function sleep(ms) {
  return new Promise(function (resolve) {
    setTimeout(resolve, ms);
  });
}

function withTimeout(promise, ms, url) {
  return new Promise(function (resolve, reject) {
    var done = false;
    var timer = setTimeout(function () {
      if (done) return;
      done = true;
      reject(new Error('Timeout after ' + ms / 1000 + 's: ' + url));
    }, ms);
    promise.then(
      function (v) {
        if (done) return;
        done = true;
        clearTimeout(timer);
        resolve(v);
      },
      function (e) {
        if (done) return;
        done = true;
        clearTimeout(timer);
        reject(e);
      }
    );
  });
}

function looksLikeHtmlPage(text) {
  var head = String(text || '').slice(0, 600).toLowerCase();
  return (
    head.indexOf('<!doctype html') !== -1 ||
    head.indexOf('<html') !== -1 ||
    head.indexOf('just a moment') !== -1 ||
    head.indexOf('cf-browser-verification') !== -1
  );
}

/** GET a text resource with timeout, retry and precise error messages. */
function getText(path, attempt) {
  attempt = attempt || 0;
  var url = absolute(path);
  var fetchApi = fetchLib && fetchLib.fetchApi;
  if (typeof fetchApi !== 'function') {
    return Promise.reject(new Error('Runtime has no fetchApi (@libs/fetch)'));
  }
  return withTimeout(
    fetchApi(url, { headers: { Accept: 'application/json, text/html;q=0.9, */*;q=0.5' } }),
    TIMEOUT_MS,
    url
  )
    .then(function (res) {
      if (!res) throw new Error('No response object for ' + url);
      if (!res.ok) {
        var err = new Error('HTTP ' + res.status + ' for ' + url);
        err.status = res.status;
        throw err;
      }
      return res.text();
    })
    .then(null, function (e) {
      var status = e && e.status;
      var retryable = !status || status === 429 || status >= 500;
      if (retryable && attempt < RETRIES) {
        return sleep(800 * (attempt + 1)).then(function () {
          return getText(path, attempt + 1);
        });
      }
      throw e;
    });
}

function getJson(path) {
  return getText(path).then(function (text) {
    if (looksLikeHtmlPage(text)) {
      throw new Error(
        'Expected JSON but the server returned an HTML page: ' + absolute(path)
      );
    }
    try {
      return JSON.parse(text);
    } catch (e) {
      throw new Error('Invalid JSON at ' + absolute(path) + ': ' + e.message);
    }
  });
}

function loadCatalog() {
  var now = Date.now();
  if (catalogCache && now - catalogTime < CATALOG_TTL_MS) {
    return Promise.resolve(catalogCache);
  }
  return getJson('catalog/books.json').then(function (data) {
    var items = (data && data.items) || [];
    if (!items.length) throw new Error('Catalog is empty: ' + absolute('catalog/books.json'));
    catalogCache = items;
    catalogTime = now;
    return items;
  });
}

function toNovelItem(b) {
  return {
    name: b.title,
    path: 'books/' + b.id,
    cover: b.cover ? absolute(b.cover) : absolute('covers/' + b.id + '.jpg'),
  };
}

function normalize(s) {
  s = String(s || '').toLowerCase();
  if (s.normalize) s = s.normalize('NFD').replace(/[̀-ͯ]/g, '');
  return s;
}

function paginate(list, pageNo) {
  var page = pageNo && pageNo > 0 ? pageNo : 1;
  var start = (page - 1) * PAGE_SIZE;
  return list.slice(start, start + PAGE_SIZE);
}

function filterValue(filters, key) {
  if (!filters || !filters[key]) return '';
  var v = filters[key].value;
  return v === undefined || v === null ? '' : v;
}

function idFromPath(path) {
  var m = String(path).match(/books\/([^/]+)/);
  if (!m) throw new Error('Unrecognised novel path: ' + path);
  return m[1];
}

function loadMeta(id) {
  if (metaCache[id]) return Promise.resolve(metaCache[id]);
  return getJson('books/' + id + '/metadata.json').then(function (m) {
    metaCache[id] = m;
    return m;
  });
}

function pad3(n) {
  var s = String(n);
  while (s.length < 3) s = '0' + s;
  return s;
}

/* ---------- live chapters (open-access pages read on demand, not copied) ---------- */

function isLiveSource(path) {
  return /^https:\/\/(books|journals)\.openedition\.org\//i.test(String(path));
}

/** Inner HTML of the <div id="..."> element, balancing nested divs. */
function divById(html, id) {
  var re = new RegExp('<div[^>]*\\bid="' + id + '"[^>]*>', 'i');
  var m = re.exec(html);
  if (!m) return '';
  var start = m.index + m[0].length;
  var depth = 1;
  var tag = /<(\/?)div\b[^>]*>/gi;
  tag.lastIndex = start;
  var t;
  while ((t = tag.exec(html))) {
    depth += t[1] ? -1 : 1;
    if (depth === 0) return html.slice(start, t.index);
  }
  return html.slice(start);
}

var KEEP_ATTR = /^(href|id|class|dir|lang|colspan|rowspan)$/i;

function cleanHtml(s) {
  s = s
    .replace(/<(script|style|noscript|iframe|form|button|svg|video|audio|nav)\b[\s\S]*?<\/\1>/gi, '')
    .replace(/<(img|input|link|meta)\b[^>]*>/gi, '')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/<span class="paranumber"[^>]*>(\d+)<\/span>/gi, '<small>[§$1] </small>');
  s = s.replace(/<([a-z][a-z0-9]*)\b([^>]*)>/gi, function (all, tagName, attrs) {
    var kept = '';
    attrs.replace(/([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*("[^"]*"|'[^']*')/g, function (a, name, val) {
      if (!KEEP_ATTR.test(name)) return '';
      if (/^href$/i.test(name) && /^["']\s*javascript:/i.test(val)) return '';
      if (/^href$/i.test(name) && /^["']\//.test(val)) return '';
      kept += ' ' + name + '=' + val;
      return '';
    });
    return '<' + tagName + kept + '>';
  });
  return s.replace(/\n{3,}/g, '\n\n').trim();
}

var LIVE_PARTS = [
  [['anchor-fulltext', 'text'], ''],
  [['anchor-bibliography', 'bibliography'], '<h3>Bibliographie</h3>'],
  [['anchor-appendix', 'appendix'], '<h3>Annexe</h3>'],
  [['anchor-footnotes', 'notes'], '<h3>Notes</h3>'],
];

function extractOpenEdition(html, url) {
  var out = [];
  var textLen = 0;
  for (var i = 0; i < LIVE_PARTS.length; i++) {
    var ids = LIVE_PARTS[i][0];
    for (var j = 0; j < ids.length; j++) {
      var frag = divById(html, ids[j]);
      if (frag && frag.replace(/<[^>]+>/g, '').trim()) {
        if (i === 0) textLen = frag.replace(/<[^>]+>/g, '').trim().length;
        out.push(LIVE_PARTS[i][1] + (i === 3 ? '<div class="note">' + frag + '</div>' : frag));
        break;
      }
    }
  }
  if (textLen < 200) {
    throw new Error('No readable full text on ' + url + ' (access restricted or page changed)');
  }
  var title = '';
  var tm = /<meta name="citation_title" content="([^"]*)"/i.exec(html);
  if (tm) title = tm[1];
  return (
    '<div class="cal-chapter">' +
    (title ? '<h2>' + title + '</h2>' : '') +
    cleanHtml(out.join('\n')) +
    '<p class="credit"><small>Source : ' + url + ' — lu en accès ouvert sur OpenEdition.</small></p></div>'
  );
}

function parseLiveChapter(url) {
  return getText(url).then(function (html) {
    if (!html) throw new Error('Empty response from ' + url);
    return extractOpenEdition(html, url);
  });
}

var plugin = {
  id: 'cinema.academic.library',
  name: 'Cinema Academic Library',
  site: SITE,
  version: VERSION,
  icon: 'icon.png',
  filters: {
    type: {
      label: 'Type',
      type: 'Picker',
      value: '',
      options: [
        { label: 'All', value: '' },
        { label: 'Books', value: 'book' },
        { label: 'Articles', value: 'article' },
        { label: 'Theses', value: 'thesis' },
      ],
    },
    lang: {
      label: 'Language',
      type: 'Picker',
      value: '',
      options: [
        { label: 'All', value: '' },
        { label: 'Français', value: 'fr' },
        { label: 'English', value: 'en' },
        { label: 'العربية', value: 'ar' },
      ],
    },
    sort: {
      label: 'Sort',
      type: 'Picker',
      value: 'relevance',
      options: [
        { label: 'Thesis relevance', value: 'relevance' },
        { label: 'Recently added', value: 'added' },
        { label: 'Newest publication', value: 'year' },
        { label: 'Title A–Z', value: 'title' },
      ],
    },
  },

  popularNovels: function (pageNo, options) {
    var filters = options && options.filters;
    var latest = options && options.showLatestNovels;
    return loadCatalog().then(function (items) {
      var type = filterValue(filters, 'type');
      var lang = filterValue(filters, 'lang');
      var sort = latest ? 'added' : filterValue(filters, 'sort') || 'relevance';
      var list = items.filter(function (b) {
        return (!type || b.type === type) && (!lang || b.lang === lang);
      });
      list = list.slice().sort(function (a, b) {
        if (sort === 'added') return String(b.added || '').localeCompare(String(a.added || ''));
        if (sort === 'year') return (b.year || 0) - (a.year || 0);
        if (sort === 'title') return normalize(a.title).localeCompare(normalize(b.title));
        return (b.relevance || 0) - (a.relevance || 0);
      });
      return paginate(list, pageNo).map(toNovelItem);
    });
  },

  searchNovels: function (searchTerm, pageNo) {
    var terms = normalize(searchTerm).split(/\s+/).filter(Boolean);
    return loadCatalog().then(function (items) {
      var list = items.filter(function (b) {
        var hay = normalize(
          [b.title, b.author, (b.subjects || []).join(' '), b.year, b.publisher, b.keywords || ''].join(' ')
        );
        for (var i = 0; i < terms.length; i++) if (hay.indexOf(terms[i]) === -1) return false;
        return true;
      });
      var phrase = terms.join(' ');
      var rank = function (b) {
        var t = normalize(b.title);
        return (t.indexOf(phrase) === 0 ? 2000 : t.indexOf(phrase) !== -1 ? 1000 : 0) + (b.relevance || 0);
      };
      list = list.slice().sort(function (a, b) {
        return rank(b) - rank(a);
      });
      return paginate(list, pageNo).map(toNovelItem);
    });
  },

  parseNovel: function (novelPath) {
    var id = idFromPath(novelPath);
    return loadMeta(id).then(function (m) {
      var chapters = (m.chapters || []).map(function (c, i) {
        var n = c.n || i + 1;
        return {
          name: c.title,
          // "live" books: chapter is read from the publisher's open-access page
          path: c.url ? c.url : 'books/' + id + '/chapters/' + (c.file || pad3(n) + '.html'),
          chapterNumber: n,
          releaseTime: m.year ? String(m.year) : null,
        };
      });
      if (!chapters.length) throw new Error('No chapters listed for ' + id);
      var summary = m.summary || '';
      var credits =
        '\n\n— ' +
        (m.license ? 'Licence: ' + m.license + '. ' : '') +
        (m.publisher ? 'Publisher: ' + m.publisher + '. ' : '') +
        (m.source ? 'Source: ' + m.source : '');
      var info = [];
      if (m.year) info.push({ label: 'Year', value: String(m.year) });
      if (m.type) info.push({ label: 'Type', value: m.type });
      if (m.license) info.push({ label: 'Licence', value: m.license });
      if (m.wordCount) info.push({ label: 'Words', value: String(m.wordCount) });
      return {
        name: m.title,
        path: 'books/' + id,
        cover: absolute(m.cover || 'covers/' + id + '.jpg'),
        author: m.author || '',
        genres: (m.subjects || []).join(','),
        summary: summary + credits,
        status: 'Completed',
        info: info,
        chapters: chapters,
      };
    });
  },

  parseChapter: function (chapterPath) {
    if (isLiveSource(chapterPath)) return parseLiveChapter(chapterPath);
    return getText(chapterPath).then(function (html) {
      if (!html || html.replace(/<[^>]+>/g, '').trim().length < 20) {
        throw new Error('Empty chapter: ' + absolute(chapterPath));
      }
      if (/<html[\s>]/i.test(html.slice(0, 600))) {
        // We publish fragments; a full page here means a host error page.
        throw new Error('Host returned a web page instead of the chapter: ' + absolute(chapterPath));
      }
      return html;
    });
  },

  resolveUrl: function (path) {
    return absolute(path);
  },
};

exports.default = plugin;
