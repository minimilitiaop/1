# language: python, file: app.py, target: any, deps: flask, requests, beautifulsoup4, lxml
"""
Flask backend for Area51 web front.
Mirrors the Enigma2 plugin's screen tree as JSON endpoints:
  /                     -> menu (top rated / latest / categories / search)
  /api/menu             -> menu list
  /api/list?url=&type=  -> paginated page list or category list
  /api/cat?url=         -> item listing (models, channels, tags, category)
  /api/video?url=       -> resolve .mp4 stream url
"""
from __future__ import annotations

import re
import time
import unicodedata
from functools import lru_cache
from urllib.parse import urljoin, quote

import requests
from flask import Flask, jsonify, request, render_template_string
from bs4 import BeautifulSoup

REFERER = "https://area51.porn/"
BASE = "https://area51.porn/"
TOP_RATED = "https://area51.porn/top-rated/"
LATEST = "https://area51.porn/videos/"
CATEGORIES = "https://area51.porn/categories/"
MODELS = "https://area51.porn/models/"
CHANNELS = "https://area51.porn/channels/"
TAGS = "https://area51.porn/tags/"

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

# ----- cache -----------------------------------------------------------------
_cache: dict[str, tuple[float, str]] = {}
CACHE_TTL = 300  # seconds


def fetch(url: str, allow_cache: bool = True) -> str:
    now = time.time()
    if allow_cache and url in _cache:
        ts, body = _cache[url]
        if now - ts < CACHE_TTL:
            return body
    r = _session.get(url, timeout=20, verify=False)
    r.raise_for_status()
    body = r.text
    _cache[url] = (now, body)
    return body


# ----- text helpers ----------------------------------------------------------
def normalize(title: str) -> str:
    try:
        return "".join(
            c for c in unicodedata.normalize("NFKD", title)
            if unicodedata.category(c) != "Mn"
        )
    except Exception:
        return title


def clean(s: str) -> str:
    return normalize(BeautifulSoup(s, "lxml").get_text()).strip()


# ----- endpoints -------------------------------------------------------------
@app.route("/")
def index():
    return render_template_string(INDEX_HTML)


@app.route("/api/menu")
def api_menu():
    return jsonify([
        {"key": "TOP RATED", "label": "Top Rated", "url": TOP_RATED},
        {"key": "LATEST",    "label": "Latest",    "url": LATEST},
        {"key": "CATEGORIES","label": "Categories","url": CATEGORIES},
        {"key": "SEARCH",    "label": "Search",    "url": TAGS},
    ])


@app.route("/api/list")
def api_list():
    """Mirrors area51X — paginated page list for top rated / latest / categories / tags."""
    base_url = request.args.get("url", "")
    kind = request.args.get("type", "")
    if not base_url:
        return jsonify({"error": "url required"}), 400

    pages = 100
    items = []
    # Top-rated and /videos/ use /page/N/ — categories/tags do too in practice.
    for i in range(1, pages + 1):
        items.append({
            "name": f"Page {i}",
            "url": f"{base_url.rstrip('/')}/page/{i}/",
        })
    return jsonify({"kind": kind, "items": items})


@app.route("/api/cat")
def api_cat():
    """Scrapes one listing page. Returns item name + url + thumb."""
    url = request.args.get("url", "")
    if not url:
        return jsonify({"error": "url required"}), 400
    try:
        html = fetch(url)
    except Exception as e:
        return jsonify({"error": str(e)}), 502

    items = []
    # Category tiles on the categories page.
    for m in re.finditer(
        r'a class="item_cat" href="([^"]+)" title="([^"]+)"',
        html, re.DOTALL,
    ):
        items.append({"name": clean(m.group(2)), "url": m.group(1), "thumb": None})

    # Video tiles on listing pages.
    if not items:
        for m in re.finditer(
            r'<div class="item.*?a href="([^"]+)" title="([^"]+)".*?src="([^"]+)"',
            html, re.DOTALL,
        ):
            items.append({
                "name": clean(m.group(2)),
                "url": m.group(1),
                "thumb": m.group(3),
            })

    # Models/channels list.
    if not items:
        soup = BeautifulSoup(html, "lxml")
        for a in soup.select('a[href*="/models/"], a[href*="/channels/"]'):
            if a.find_parent(class_="item"):
                continue
            name = a.get_text(strip=True)
            href = a.get("href", "")
            if name and href and "/page/" not in href:
                items.append({
                    "name": clean(name),
                    "url": urljoin(BASE, href),
                    "thumb": None,
                })

    # tag cloud
    if not items:
        for m in re.finditer(r'a href="([^"]*/tags/[^"]+)"[^>]*>(.*?)</a>', html, re.DOTALL):
            name = clean(re.sub(r"<[^>]+>", "", m.group(2)))
            if name and not name.startswith("<"):
                items.append({"name": name, "url": m.group(1), "thumb": None})

    # dedupe
    seen = set()
    out = []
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

    n1 = html.find('class="player')
    n2 = html.find('sponsor">', n1)
    chunk = html[n1:n2] if n1 >= 0 else html

    m = re.search(r"video_url:\s*'([^']+)'", chunk)
    if not m:
        m = re.search(r'video_url:\s*"([^"]+)"', chunk)
    if not m:
        return jsonify({"error": "no stream url found"}), 404

    stream = m.group(1).replace(".mp4/", ".mp4")
    return jsonify({"url": stream})


# -----------------------------------------------------------------------------
# Inline HTML — served at /. Single-page, no build step. Talks to /api/*.
# -----------------------------------------------------------------------------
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
  header { padding:16px 20px; display:flex; align-items:center; gap:12px;
           border-bottom:1px solid #222; position:sticky; top:0; background:var(--bg); z-index:5; }
  header h1 { margin:0; font-size:18px; letter-spacing:.5px; color:var(--acc); }
  #crumb { color:var(--dim); font-size:13px; }
  main { padding:20px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(180px,1fr)); gap:14px; }
  .card { background:var(--panel); border-radius:10px; overflow:hidden; cursor:pointer;
          transition:transform .12s, box-shadow .12s; }
  .card:hover { transform:translateY(-2px); box-shadow:0 6px 20px rgba(0,0,0,.4); }
  .card .thumb { width:100%; aspect-ratio:16/10; background:#222 center/cover no-repeat; }
  .card .meta { padding:10px 12px; }
  .card .name { font-size:14px; font-weight:600; line-height:1.25;
                display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical;
                overflow:hidden; }
  .card .sub { font-size:12px; color:var(--dim); margin-top:4px; }
  .menu a { display:block; padding:14px 16px; background:var(--panel); border-radius:10px;
            color:var(--fg); text-decoration:none; margin-bottom:10px; font-weight:600; }
  .menu a:hover { outline:1px solid var(--acc); }
  .search { display:flex; gap:8px; margin-bottom:16px; }
  .search input { flex:1; padding:10px 12px; background:var(--panel); border:1px solid #222;
                  color:var(--fg); border-radius:8px; }
  .search button { padding:10px 16px; background:var(--acc); color:#fff; border:0;
                   border-radius:8px; cursor:pointer; font-weight:600; }
  .back { background:transparent; color:var(--dim); border:1px solid #222; padding:6px 12px;
          border-radius:6px; cursor:pointer; font-size:13px; }
  .back:hover { color:var(--fg); }
  #player-wrap { position:fixed; inset:0; background:rgba(0,0,0,.92); display:none;
                 align-items:center; justify-content:center; z-index:20; padding:20px; }
  #player-wrap.open { display:flex; }
  #player-wrap video { max-width:100%; max-height:100%; background:#000; border-radius:8px; }
  #player-close { position:absolute; top:14px; right:18px; background:var(--acc); color:#fff;
                  border:0; padding:8px 14px; border-radius:6px; cursor:pointer; font-weight:600; }
  .err { color:#ff8080; padding:12px; background:#1a0e10; border-radius:8px; }
  .loader { color:var(--dim); padding:20px; }
</style>
</head>
<body>
<header>
  <h1>AREA51</h1>
  <span id="crumb">menu</span>
  <button class="back" id="back" style="margin-left:auto; display:none;">← back</button>
</header>
<main>
  <div id="search-bar" class="search" style="display:none;">
    <input id="search-input" placeholder="search tag / model…" autocomplete="off">
    <button id="search-go">search</button>
  </div>
  <div id="content"><div class="loader">loading…</div></div>
</main>

<div id="player-wrap">
  <button id="player-close">close</button>
  <video id="player" controls playsinline></video>
</div>

<script>
const content   = document.getElementById('content');
const crumb     = document.getElementById('crumb');
const backBtn   = document.getElementById('back');
const searchBar = document.getElementById('search-bar');
const searchIn  = document.getElementById('search-input');
const searchGo  = document.getElementById('search-go');
const playerWrap= document.getElementById('player-wrap');
const player    = document.getElementById('player');

const stack = [];   // breadcrumb stack of { render: fn }

const el = (tag, attrs={}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k,v] of Object.entries(attrs)) {
    if (k === 'class') n.className = v;
    else if (k === 'style') n.style.cssText = v;
    else n[k] = v;
  }
  kids.forEach(k => n.append(k));
  return n;
};

async function api(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error(await r.text());
  return r.json();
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

// ---- views -----------------------------------------------------------------
async function viewMenu() {
  crumb.textContent = 'menu';
  searchBar.style.display = 'none';
  content.innerHTML = '<div class="loader">loading…</div>';
  const menu = await api('/api/menu');
  const wrap = el('div', { class: 'menu' });
  menu.forEach(item => {
    const a = el('a', { href: '#', textContent: item.label });
    a.onclick = (e) => {
      e.preventDefault();
      if (item.key === 'SEARCH') {
        showSearch();
        return;
      }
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
  pushView('search: ' + q, () => viewList({ key: 'SEARCH', label: 'Search: ' + q, url }));
};
searchIn.onkeydown = (e) => { if (e.key === 'Enter') searchGo.click(); };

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
    const meta  = el('div', { class: 'meta' });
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
  const data = await api('/api/cat?url=' + encodeURIComponent(pageItem.url));
  if (!data.items || data.items.length === 0) {
    content.replaceChildren(el('div', { class: 'err', textContent: 'no items found' }));
    return;
  }
  const grid = el('div', { class: 'grid' });
  data.items.forEach(it => {
    const card = el('div', { class: 'card' });
    const thumb = el('div', { class: 'thumb',
      style: it.thumb ? `background-image:url('${it.thumb}')` : '' });
    const meta = el('div', { class: 'meta' });
    meta.append(el('div', { class: 'name', textContent: it.name }));
    card.append(thumb, meta);
    card.onclick = () => {
      // category tile → new list; video tile → play directly
      if (it.url.includes('/categories/')) {
        pushView(it.name, () => viewList({ key: 'CATEGORIES', label: it.name, url: it.url }));
      } else {
        playVideo(it);
      }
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
    player.src = data.url;
    player.play().catch(()=>{});
  } catch (e) {
    playerWrap.classList.remove('open');
    alert('could not resolve stream: ' + e.message);
  }
}

document.getElementById('player-close').onclick = () => {
  player.pause(); player.src = ''; playerWrap.classList.remove('open');
};

// ---- boot ------------------------------------------------------------------
window.addEventListener('DOMContentLoaded', () => {
  pushView('menu', viewMenu);
});
</script>
</body>
</html>
"""

if __name__ == "__main__":
    # Dev server. Production: gunicorn -w 4 -b 0.0.0.0:8000 app:app
    app.run(host="0.0.0.0", port=8000, debug=False)
