// language: javascript, file: index.js
import express from 'express';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import * as cheerio from 'cheerio';
import https from 'node:https';
import http from 'node:http';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const app = express();
const PORT = process.env.PORT || 8000;

const REFERER = "https://area51.porn/";
const TOP_RATED = "https://area51.porn/top-rated/";
const LATEST = "https://area51.porn/videos/";
const TAGS = "https://area51.porn/tags/";
const CATEGORIES = TAGS;

// --- CORS PROTECTION ---
// Set ALLOWED_ORIGIN in Render environment variables to your exact URL.
const ALLOWED_ORIGIN = process.env.ALLOWED_ORIGIN || "*";

app.use((req, res, next) => {
  const origin = req.headers.origin;
  
  if (ALLOWED_ORIGIN === "*" || origin === ALLOWED_ORIGIN) {
    res.setHeader('Access-Control-Allow-Origin', origin || ALLOWED_ORIGIN);
    res.setHeader('Access-Control-Allow-Methods', 'GET, OPTIONS');
    res.setHeader('Access-Control-Allow-Headers', 'Range, Content-Type');
  }
  
  if (req.method === 'OPTIONS') {
    return res.sendStatus(204);
  }
  next();
});

const HEADERS = {
  "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
  "Referer": REFERER,
  "Accept-Language": "en-US,en;q=0.9",
};

const cache = new Map();
const CACHE_TTL = 300000; // 5 mins

async function fetchHtml(url, allowCache = true) {
  if (allowCache && cache.has(url)) {
    const { ts, html } = cache.get(url);
    if (Date.now() - ts < CACHE_TTL) return html;
  }
  
  const res = await fetch(url, { headers: HEADERS });
  if (!res.ok) throw new Error(`Upstream ${res.status}`);
  const html = await res.text();
  
  if (allowCache) cache.set(url, { ts: Date.now(), html });
  return html;
}

function cleanName(str) {
  if (!str) return "";
  return str.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").trim();
}

function pageUrl(root, n) {
  return `${root.replace(/\/$/, '')}/${n}/`;
}

// --- API Routes ---

app.get('/api/menu', (req, res) => {
  res.json([
    { key: "TOP RATED", label: "Top Rated", url: TOP_RATED },
    { key: "LATEST", label: "Latest", url: LATEST },
    { key: "CATEGORIES", label: "Categories", url: CATEGORIES },
    { key: "SEARCH", label: "Search", url: TAGS },
  ]);
});

app.get('/api/list', (req, res) => {
  const baseUrl = req.query.url;
  if (!baseUrl) return res.status(400).json({ error: "url required" });
  
  const items = [];
  for (let i = 1; i <= 50; i++) {
    items.push({ name: `Page ${i}`, url: pageUrl(baseUrl, i) });
  }
  res.json({ items });
});

app.get('/api/cat', async (req, res) => {
  const url = req.query.url;
  if (!url) return res.status(400).json({ error: "url required" });

  try {
    const html = await fetchHtml(url);
    const items = [];
    const seen = new Set();

    const videoRegex = /<div class="item.*?a href="([^"]+)" title="([^"]+)".*?src="([^"]+)"/gs;
    let match;
    while ((match = videoRegex.exec(html)) !== null) {
      if (!seen.has(match[1])) {
        seen.add(match[1]);
        items.push({
          name: cleanName(cheerio.load(match[2]).text()),
          url: match[1],
          thumb: match[3]
        });
      }
    }

    const catRegex = /a class="item_cat" href="([^"]+)" title="([^"]+)"/gs;
    while ((match = catRegex.exec(html)) !== null) {
      if (!seen.has(match[1])) {
        seen.add(match[1]);
        items.push({ name: cleanName(match[2]), url: match[1], thumb: null });
      }
    }

    res.json({ items });
  } catch (e) {
    res.status(502).json({ error: e.message });
  }
});

app.get('/api/video', async (req, res) => {
  const url = req.query.url;
  if (!url) return res.status(400).json({ error: "url required" });

  try {
    const html = await fetchHtml(url, false);
    const match = html.match(/video_url:\s*'([^']+)'/) || html.match(/video_url:\s*"([^"]+)"/);
    
    if (!match) return res.status(404).json({ error: "no stream url found" });
    
    const streamUrl = match[1].replace(".mp4/", ".mp4");
    res.json({ url: streamUrl });
  } catch (e) {
    res.status(502).json({ error: e.message });
  }
});

// --- 302-Aware Stream Proxy ---
app.get('/proxy', (req, res) => {
  const initialUrl = req.query.url;
  if (!initialUrl) return res.status(400).json({ error: "url required" });

  const reqHeaders = {
    "User-Agent": HEADERS["User-Agent"],
    "Referer": REFERER,
    "Origin": "https://area51.porn",
    "Accept": "*/*",
  };
  
  if (req.headers.range) {
    reqHeaders["Range"] = req.headers.range;
  }

  let redirects = 0;
  const maxRedirects = 5;

  const fetchStream = (url) => {
    const isHttps = url.startsWith('https');
    const client = isHttps ? https : http;

    const proxyReq = client.get(url, { headers: reqHeaders }, (proxyRes) => {
      // Handle 301, 302, 307, 308
      if ([301, 302, 307, 308].includes(proxyRes.statusCode) && proxyRes.headers.location) {
        if (redirects >= maxRedirects) {
          if (!res.headersSent) res.status(508).json({ error: "Too many redirects" });
          return;
        }
        redirects++;
        const nextUrl = new URL(proxyRes.headers.location, url).href;
        proxyRes.resume(); // consume body
        fetchStream(nextUrl);
        return;
      }

      if (proxyRes.statusCode >= 400) {
        if (!res.headersSent) res.status(proxyRes.statusCode).json({ error: `CDN error ${proxyRes.statusCode}` });
        return;
      }

      res.setHeader('Content-Type', proxyRes.headers['content-type'] || 'video/mp4');
      res.setHeader('Accept-Ranges', 'bytes');
      res.setHeader('Cache-Control', 'no-store');
      
      if (proxyRes.headers['content-length']) {
        res.setHeader('Content-Length', proxyRes.headers['content-length']);
      }
      if (proxyRes.headers['content-range']) {
        res.setHeader('Content-Range', proxyRes.headers['content-range']);
      }

      res.writeHead(proxyRes.statusCode);
      proxyRes.pipe(res);
    });

    proxyReq.on('error', (err) => {
      if (!res.headersSent) res.status(502).json({ error: err.message });
    });
  };

  fetchStream(initialUrl);
});

// --- Frontend ---
app.use(express.static(path.join(__dirname, 'public')));
app.use((req, res) => {
  res.sendFile(path.join(__dirname, 'public', 'index.html'));
});

app.listen(PORT, () => {
  console.log(`Server listening on port ${PORT}`);
});
