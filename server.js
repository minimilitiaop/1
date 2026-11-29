// language: javascript, file: server.js
/**
 * Optional dev proxy — mirrors what vite.config.js already does.
 * Run alongside Flask if you want a single origin on :3000 instead of :5173.
 *   node server.js
 */
import http from 'node:http';
import { createProxyMiddleware } from 'http-proxy-middleware';
import express from 'express';

const app = express();
const TARGET = process.env.BACKEND_URL || 'http://localhost:8000';

app.use('/api',   createProxyMiddleware({ target: TARGET, changeOrigin: true }));
app.use('/proxy', createProxyMiddleware({ target: TARGET, changeOrigin: true }));

const server = http.createServer(app);
const PORT = process.env.PORT || 3000;
server.listen(PORT, '0.0.0.0', () => {
  console.log(`dev proxy on :${PORT} → ${TARGET}`);
});
