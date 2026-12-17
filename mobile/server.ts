import { existsSync } from 'node:fs';
import path from 'node:path';
import { createServer as createHttpServer } from 'node:http';
import express from 'express';

// Load local configuration before the API; Vite never receives these secrets.
if (existsSync('.env.local')) process.loadEnvFile('.env.local');
else if (existsSync('.env')) process.loadEnvFile('.env');
const { app } = await import('./api/index');
const port = Number(process.env.PORT || 3107);
const host = process.env.HOST || '127.0.0.1';
const httpServer = createHttpServer(app);
if (process.env.NODE_ENV !== 'production') {
  const { createServer } = await import('vite');
  const vite = await createServer({ server: { middlewareMode: true, hmr: { server: httpServer } }, appType: 'spa' });
  app.use(vite.middlewares);
} else {
  app.use(express.static(path.resolve('dist'), { setHeaders(res, file) { if (file.endsWith('.html') || file.endsWith('mindmate-push-sw.js')) res.setHeader('Cache-Control', 'no-cache'); } }));
  app.get('*', (_req, res) => res.sendFile(path.resolve('dist/index.html')));
}
httpServer.listen(port, host, () => console.log('MindMate mobile: http://' + host + ':' + port));
