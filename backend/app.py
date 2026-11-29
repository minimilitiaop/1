# language: python, file: backend/app.py, target: Termux/py3.14, deps: flask requests beautifulsoup4 lxml
"""
Area51 backend. Flask serves JSON on :8000. React frontend on :5173 hits it
either through Vite's proxy (dev) or directly with CORS.
"""
from __future__ import annotations

import re
import time
import unicodedata

import requests
import urllib3
from bs4 import BeautifulSoup
from flask import (Flask, Response, jsonify, request, stream_with_context)

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

REFERER    = "https://area51.porn/"
BASE       = "https://area51.porn/"
TOP_RATED  = "https://area51.porn/top-rated/"
LATEST     = "https://area51.porn/videos/"
TAGS       = "https://area51.porn/tags/"
MODELS     = "https://area51.porn/models/"
CHANNELS   = "https://area51.porn/channels/"
CATEGORIES = TAGS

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


# ----- CORS (open — Vite dev only, tighten before any public deploy) ---------
@app.after_request
def _cors(resp):
    resp.headers["Access-Control-Allow-Origin"]  = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Range, Content-Type"
    return resp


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


# ----- API -------------------------------------------------------------------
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
    url = request.args.get("url", "")
    if not url:
        return jsonify({"error": "url required"}), 400

    req_headers = {
        "User-Agent": HEADERS["User-Agent"],
        "Referer":    REFERER,
        "Origin":     REFERER.rstrip("/"),
        "Accept":     "*/*",
    }
    rng = request.headers.get("Range")
    if rng:
        req_headers["Range"] = rng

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

    return Response(stream_with_context(generate()),
                    status=upstream.status_code,
                    headers=resp_headers)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False, threaded=True)
