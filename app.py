# language: python, file: app.py, target: Termux/py3.14, deps: flask requests beautifulsoup4 lxml
"""
Area51 web front. Flask backend + single-page HTML frontend.
Endpoints:
  /                     -> UI
  /api/menu             -> top-level menu
  /api/list?url=&type=  -> paginated page list (/root/N/ grammar)
  /api/cat?url=         -> item listing (verified 45-hit regex)
  /api/video?url=       -> .mp4 resolver (verified working)
  /proxy?url=           -> streams media with Referer attached (Range-aware)
"""
from __future__ import annotations

import re
import time
import unicodedata

import requests
import urllib3
from bs4 import BeautifulSoup
from flask import (Flask, Response, jsonify, render_template_string,
                   request, stream_with_context)

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

REFERER    = "https://area51.porn/"
BASE       = "https://area51.porn/"
TOP_RATED  = "https://area51.porn/top-rated/"
LATEST     = "https://area51.porn/videos/"
TAGS       = "https://area51.porn/tags/"
MODELS     = "https://area51.porn/models/"
CHANNELS   = "https://area51.porn/channels/"
CATEGORIES = TAGS  # /categories/ 404s; tags serves the same purpose

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0 Safari/537.36"
    ),
    "Referer": REFERER,
    "Accept-Language": "en-US,en;q=0.9",
}

app = Flask(__name__)
_session = requests.Session()
_session.headers.update(HEADERS)

_cache: dict[str, tuple[float, str]] = {}
CACHE_TTL = 300


# ----- helpers ---------------------------------------------------------------
def fetch(url: str, allow_cache: bool = True) -> str:
    now = time.time()
    if allow_cache and url in _cache:
        ts, body = _cache[url]
        if now - ts < CACHE_TTL:
            return body
    r = _session.get(url, timeout=(5, 20), verify=False)
    r.raise_for_status()
    _cache[url] = (now, r.text)
    return r.text


def normalize(title: str) -> str:
    try:
        return "".join(c for c in unicodedata.normalize("NFKD", title)
                       if unicodedata.category(c) != "Mn")
    except Exception:
        return title


def clean(s: str) -> str:
    return normalize(BeautifulSoup(s, "lxml").get_text()).strip()


def page_url(root: str, n: int) -> str:
    return f"{root.rstrip('/')}/{n}/"


# ----- API endpoints ---------------------------------------------------------
@app.route("/")
def index():
    return render_template_string(INDEX_HTML)


@app.route("/api/menu")
def api_menu():
    return jsonify([
        {"key": "TOP RATED",  "label": "Top Rated",  "url": TOP_RATED},
        {"key": "LATEST",     "label": "Latest",     "url": LATEST},
        {"key": "CATEGORIES", "label": "Categories", "url": CATEGORIES},
        {"key": "SEARCH",     "label": "Search",     "url": TAGS},
    ])


@app.route("/api/list")
def api_list():
    base_url = request.args.get("url", "")
    kind = request.args.get("type", "")
    if not base_url:
        return jsonify({"error": "url required"}), 400
    items = [{"name": f"Page {i}", "url": page_url(base_url, i)}
             for i in range(1, 101)]
    return jsonify({"kind": kind, "items": items})


@app.route("/api/cat")
def api_cat():
    url = request.args.get("url", "")
    if not url:
        return jsonify({"error": "url required"}), 400
    try:
        html = fetch(url)
    except Exception as e:
        return jsonify({"error": str(e)}), 502

    items = []
    for m in re.finditer(r'a class="item_cat" href="([^"]+)" title="([^"]+)"',
                         html, re.DOTALL):
        items.append({"name": clean(m.group(2)), "url": m.group(1), "thumb": None})

    for m in re.finditer(
        r'<div class="item.*?a href="([^"]+)" title="([^"]+)".*?src="([^"]+)"',
        html, re.DOTALL,
    ):
        items.append({"name": clean(m.group(2)),
                      "url": m.group(1),
                      "thumb": m.group(3)})

    seen, out = set(), []
    for it in items:
        if it["url"] in seen:
            continue
        seen.add(it["url"])
        out.append(it)
    return jsonify({"items": out})


@app.route("/api/video")
def api_video():
    url = request.args.get("url", "")
    if not url:
        return jsonify({"error": "url required"}), 400
    try:
        html = fetch(url, allow_cache=False)
    except Exception as e:
        return jsonify({"error": str(e)}), 502

    m = re.search(r"video_url:\s*'([^']+)'", html)
    if not m:
        m = re.search(r'video_url:\s*"([^"]+)"', html)
    if not m:
        return jsonify({"error": "no stream url found"}), 404
    return jsonify({"url": m.group(1).replace(".mp4/", ".mp4")})


@app.route("/proxy")
def proxy():
    """
    Streams a media URL server-side with Referer/Origin attached.
    Range headers forwarded for seek. Chunked to keep memory flat on Termux.
    """
    url = request.args.get("url", "")
    if not url:
        return jsonify({"error": "url required"}), 400

    req_headers = {
        "User-Agent": HEADERS["User-Agent"],
        "Referer":    REFERER,
        "Origin":     REFERER.rstrip("/"),
        "Accept":     "*/*",
    }
    range_header = request.headers.get("Range")
    if range_header:
        req_headers["Range"] = range_header

    try:
        upstream = _session.get(url, headers=req_headers, stream=True,
                                timeout=(10, 120), verify=False)
    except Exception as e:
        return jsonify({"error": str(e)}), 502

    if upstream.status_code >= 400:
        upstream.close()
        return jsonify({"error": f"upstream {upstream.status_code}"}), upstream.status_code

    resp_headers = {
        "Content-Type":  upstream.headers.get("Content-Type", "video/mp4"),
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
    }
    for h in ("Content-Length", "Content-Range"):
        if h in upstream.headers:
            resp_headers[h] = upstream.headers[h]

    def generate():
        try:
            for chunk in upstream.iter_content(chunk_size=65536):
                if chunk:
                    yield chunk
        finally:
            upstream.close()

    return Response(
        stream_with_context(generate()),
        status=upstream.status_code,
        headers=resp_headers,
    )


# ----- frontend --------------------------------------------------------------
INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Area51</title>
<style>
  :root { --bg:#0b0b0d; --panel:#141418; --fg:#e7e7ea; --dim:#8a8a92; --acc:#ff3b6b; }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--fg);
         font: 15px/1.4 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
  header { padding:14px 16px; display:flex; align-items:center; gap:12px;
           border-bottom:1px solid #222; position:sticky; top:0;
           background:var(--bg); z-index:5; }
  header h1 { margin:0; font-size:18px; letter-spacing:.5px; color:var(--acc); }
  #crumb { color:var(--dim); font-size:13px; flex:1; min-width:0;
           overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  main { padding:14px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(150px,1fr));
          gap:10px; }
  .card { background:var(--panel); border-radius:10px; overflow:hidden;
          cursor:pointer; transition:transform .12s, box-shadow .12s; }
  .card:hover { transform:translateY(-2px); box-shadow:0 6px 20px rgba(0,0,0,.4); }
  .card .thumb { width:100%; aspect-ratio:16/10; background:#222 center/cover no-repeat; }
  .card .meta { padding:8px 10px; }
  .card .name { font-size:13px; font-weight:600; line-height:1.25;
                display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical;
                overflow:hidden; }
  .menu a { display:block; padding:14px 16px; background:var(--panel);
            border-radius:10px; color:var(--fg); text-decoration:none;
            margin-bottom:10px; font-weight:600; }
  .menu a:hover { outline:1px solid var(--acc); }
  .search { display:flex; gap:8px; margin-bottom:14px; }
  .search input { flex:1; padding:10px 12px; background:var(--panel);
                  border:1px solid #222; color:var(--fg); border-radius:8px;
                  font-size:14px; }
  .search button { padding:10px 16px; background:var(--acc); color:#fff;
                   border:0; border-radius:8px; cursor:pointer; font-weight:600; }
  .back { background:transparent; color:var(--dim); border:1px solid #222;
          padding:6px 12px; border-radius:6px; cursor:pointer; font-size:13px; }
  .back:hover { color:var(--fg); }
  #player-wrap { position:fixed; inset:0; background:rgba(0,0,0,.95);
                 display:none; align-items:center; justify-content:center;
                 z-index:20; padding:10px; }
  #player-wrap.open { display:flex; }
  #player-wrap video { max-width:100%; max-height:100%; background:#000;
                       border-radius:8px; }
  #player-close { position:absolute; top:14px; right:14px; background:var(--acc);
                  color:#fff; border:0; padding:8px 14px; border-radius:6px;
                  cursor:pointer; font-weight:600; }
  .err { color:#ff8080; padding:12px; background:#1a0e10; border-radius:8px; }
  .loader { color:var(--dim); padding:20px; text-align:center; }
</style>
</head>
<body>
<header>
  <h1>AREA51</h1>
  <span id="crumb">menu</span>
  <button class="back" id="back" style="display:none;">← back</button>
</header>
<main>
  <div id="search-bar" class="search" style="display:none;">
    <input id="search-input" placeholder="search tag…" autocomplete="off">
    <button id="search-go">search</button>
  </div>
  <div id="content"><div class="loader">loading…</div></div>
</main>

<div id="player-wrap">
  <button id="player-close">close</button>
  <video id="player" controls playsinline></video>
</div>

<script>
const content    = document.getElementById('content');
const crumb      = document.getElementById('crumb');
const backBtn    = document.getElementById('back');
const searchBar  = document.getElementById('search-bar');
const searchIn   = document.getElementById('search-input');
const searchGo   = document.getElementById('search-go');
const playerWrap = document.getElementById('player-wrap');
const player     = document.getElementById('player');

const stack = [];

const el = (tag, attrs = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') n.className = v;
    else if (k === 'style') n.style.cssText = v;
    else n[k] = v;
  }
  kids.forEach(k => n.append(k));
  return n;
};

async function api(path) {
  const r = await fetch(path);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}

function pushView(crumbText, renderFn) {
  stack.push({ crumb: crumbText, render: renderFn });
  backBtn.style.display = stack.length > 1 ? 'inline-block' : 'none';
  renderFn();
}

function goBack() {
  if (stack.length <= 1) return;
  stack.pop();
  const top = stack[stack.length - 1];
  backBtn.style.display = stack.length > 1 ? 'inline-block' : 'none';
  top.render();
}
backBtn.onclick = goBack;

async function viewMenu() {
  crumb.textContent = 'menu';
  searchBar.style.display = 'none';
  content.innerHTML = '<div class="loader">loading…</div>';
  const menu = await api('/api/menu');
  const wrap = el('div', { class: 'menu' });
  menu.forEach(item => {
    const a = el('a', { href: '#', textContent: item.label });
    a.onclick = e => {
      e.preventDefault();
      if (item.key === 'SEARCH') { showSearch(); return; }
      pushView(item.label, () => viewList(item));
    };
    wrap.append(a);
  });
  content.replaceChildren(wrap);
}

function showSearch() {
  searchBar.style.display = 'flex';
  searchIn.focus();
}

searchGo.onclick = () => {
  const q = searchIn.value.trim().replace(/\s+/g, '-').toLowerCase();
  if (!q) return;
  const url = 'https://area51.porn/tags/' + encodeURIComponent(q) + '/';
  pushView('search: ' + q, () =>
    viewList({ key: 'SEARCH', label: 'Search: ' + q, url }));
};
searchIn.onkeydown = e => { if (e.key === 'Enter') searchGo.click(); };

async function viewList(item) {
  crumb.textContent = item.label;
  searchBar.style.display = 'none';
  content.innerHTML = '<div class="loader">loading…</div>';
  const data = await api('/api/list?url=' + encodeURIComponent(item.url) +
                         '&type=' + encodeURIComponent(item.key));
  const grid = el('div', { class: 'grid' });
  data.items.forEach(p => {
    const card = el('div', { class: 'card' });
    const thumb = el('div', { class: 'thumb' });
    const meta = el('div', { class: 'meta' });
    meta.append(el('div', { class: 'name', textContent: p.name }));
    card.append(thumb, meta);
    card.onclick = () => pushView(p.name, () => viewCat(p, item.key));
    grid.append(card);
  });
  content.replaceChildren(grid);
}

async function viewCat(pageItem, kind) {
  crumb.textContent = pageItem.name;
  searchBar.style.display = 'none';
  content.innerHTML = '<div class="loader">loading…</div>';
  let data;
  try { data = await api('/api/cat?url=' + encodeURIComponent(pageItem.url)); }
  catch (e) {
    content.replaceChildren(el('div', { class: 'err', textContent: e.message }));
    return;
  }
  if (!data.items || !data.items.length) {
    content.replaceChildren(el('div', { class: 'err', textContent: 'no items' }));
    return;
  }
  const grid = el('div', { class: 'grid' });
  data.items.forEach(it => {
    const card = el('div', { class: 'card' });
    const thumb = el('div', {
      class: 'thumb',
      style: it.thumb ? `background-image:url('${it.thumb}')` : '',
    });
    const meta = el('div', { class: 'meta' });
    meta.append(el('div', { class: 'name', textContent: it.name }));
    card.append(thumb, meta);
    card.onclick = () => {
      if (it.url.includes('/view/')) playVideo(it);
      else pushView(it.name, () => viewList({ key: kind, label: it.name, url: it.url }));
    };
    grid.append(card);
  });
  content.replaceChildren(grid);
}

async function playVideo(item) {
  playerWrap.classList.add('open');
  player.src = '';
  try {
    const data = await api('/api/video?url=' + encodeURIComponent(item.url));
    player.src = '/proxy?url=' + encodeURIComponent(data.url);
    player.play().catch(() => {});
  } catch (e) {
    playerWrap.classList.remove('open');
    alert('stream error: ' + e.message);
  }
}

document.getElementById('player-close').onclick = () => {
  player.pause(); player.src = ''; playerWrap.classList.remove('open');
};

window.addEventListener('DOMContentLoaded', () => pushView('menu', viewMenu));
</script>
</body>
</html>
"""

if __name__ == "__main__":
    # threaded=True is load-bearing — without it a single slow scrape
    # queues every other request behind it.
    app.run(host="0.0.0.0", port=8000, debug=False, threaded=True)
