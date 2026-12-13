import { createReadStream, cpSync, existsSync, mkdirSync, readFileSync, realpathSync, statSync } from 'node:fs';
import { createServer, request } from 'node:http';
import { dirname, extname, isAbsolute, join, relative, resolve } from 'node:path';
import { pipeline } from 'node:stream';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

const script = fileURLToPath(import.meta.url);
const packaged = existsSync(join(dirname(script), 'surface.json'));
const project = packaged ? dirname(script) : process.cwd();
const staticRoot = packaged ? join(project, 'static') : resolve(dirname(script), '../main/resources/static');
const media = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.json': 'application/json', '.webmanifest': 'application/manifest+json',
  '.webp': 'image/webp', '.png': 'image/png', '.svg': 'image/svg+xml', '.ico': 'image/x-icon',
  '.jpg': 'image/jpeg', '.woff2': 'font/woff2', '.wasm': 'application/wasm',
};
const hopHeaders = new Set([
  'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization',
  'te', 'trailer', 'transfer-encoding', 'upgrade', 'forwarded',
]);

function within(root, path) {
  const rel = relative(root, path);
  return !isAbsolute(rel) && rel !== '..' && !rel.startsWith('..\\') && !rel.startsWith('../');
}

function assetPath(root, route) {
  const real = realpathSync(resolve(root, route.slice(1)));
  if (!within(root, real)) throw new Error('asset-outside-static-root');
  return real;
}

function safeRoute(path) {
  return /^\/(?:[a-zA-Z0-9_@.-]+\/)*[a-zA-Z0-9_@.-]*$/.test(path)
    && !path.split('/').some(part => part.startsWith('.'));
}

function allowedAsset(paths, path) {
  return paths.some(base => base.endsWith('/') ? path.startsWith(base) : path === base);
}

function loopbackOrigin(value) {
  const url = new URL(value);
  if (url.protocol !== 'http:' || !/^127\.0\.0\.[1-9]\d{0,2}$/.test(url.hostname)
      || !url.port || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw new Error('expected-explicit-http-loopback-origin');
  }
  return url;
}

function readSurface() {
  const config = JSON.parse(readFileSync(join(project, 'surface.json'), 'utf8'));
  if (!config.assets.every(safeRoute) || !allowedAsset(config.assets, config.entry)) {
    throw new Error('invalid-surface-assets');
  }
  return config;
}

function eligibleArtifactAsset(source) {
  const name = source.split(/[\\/]/).at(-1);
  return !name.startsWith('.') && (statSync(source).isDirectory() || Boolean(media[extname(source)]));
}

function build(surface, output) {
  if (!output) throw new Error('build-requires-out');
  const root = realpathSync(staticRoot);
  const target = resolve(output);
  if (within(root, target)) throw new Error('output-overlaps-static-source');
  const sources = surface.assets.map(route => [route.slice(1), assetPath(root, route)]);
  mkdirSync(dirname(target), { recursive: true });
  if (within(root, join(realpathSync(dirname(target)), target.split(/[\\/]/).at(-1)))) {
    throw new Error('output-overlaps-static-source');
  }
  mkdirSync(target);
  for (const [name, source] of sources) {
    const destination = join(target, 'static', name);
    cpSync(source, destination, {
      recursive: true, force: false, errorOnExist: true,
      filter: path => within(root, realpathSync(path)) && eligibleArtifactAsset(path),
      dereference: true,
    });
  }
  cpSync(script, join(target, 'preview.mjs'));
  cpSync(join(project, 'surface.json'), join(target, 'surface.json'));
  console.log(JSON.stringify({ action: 'built', surface: surface.name, artifact: target }));
}

function proxyHeaders(headers) {
  const connection = new Set((headers.connection || '').toLowerCase().split(',').map(value => value.trim()));
  return Object.fromEntries(Object.entries(headers).filter(([key]) =>
    !hopHeaders.has(key) && !connection.has(key) && !key.startsWith('x-forwarded-')));
}

function reply(response, status, message, headers = {}) {
  response.writeHead(status, { 'cache-control': 'no-store', ...headers });
  response.end(message);
}

function forward(incoming, outgoing, upstream) {
  if (!upstream) return reply(outgoing, 503, 'Shared service has no configured origin.');
  const options = { method: incoming.method, path: incoming.url, headers: proxyHeaders(incoming.headers) };
  const peer = request(upstream, options, response => {
    outgoing.writeHead(response.statusCode, proxyHeaders(response.headers));
    pipeline(response, outgoing, () => {});
  });
  peer.setTimeout(120_000, () => peer.destroy());
  peer.on('error', () => {
    if (!outgoing.headersSent) reply(outgoing, 502, 'Shared service unavailable.');
    else outgoing.destroy();
  });
  outgoing.on('close', () => peer.destroy());
  pipeline(incoming, peer, () => {});
}

function matchesRoute(pattern, path) {
  if (pattern === path) return true;
  if (!pattern.includes('/:id')) return false;
  const [start, end] = pattern.split('/:id');
  if (!path.startsWith(start + '/')) return false;
  const [id, ...tail] = path.slice(start.length + 1).split('/');
  return /^[A-Za-z0-9_-]+$/.test(id) && (tail.length ? '/' + tail.join('/') : '') === end;
}

function staticFile(root, path, incoming, outgoing) {
  try {
    const asset = assetPath(root, path);
    const type = media[extname(asset)];
    const file = statSync(asset);
    if (!type || !file.isFile()) return reply(outgoing, 404, 'Asset not found.');
    outgoing.writeHead(200, {
      'cache-control': 'no-store', 'content-type': type,
      'content-length': file.size, 'x-content-type-options': 'nosniff',
    });
    if (incoming.method === 'HEAD') return outgoing.end();
    pipeline(createReadStream(asset), outgoing, () => {});
  } catch {
    reply(outgoing, 404, 'Asset not found.');
  }
}

function handleRequest(surface, root, origins, authority, incoming, outgoing) {
  if (incoming.headers.host !== authority) return reply(outgoing, 421, 'Unexpected host.');
  const [rawPath, ...query] = (incoming.url ?? '').split('?');
  if (!safeRoute(rawPath)) return reply(outgoing, 400, 'Invalid path.');
  if (incoming.headers.origin && incoming.headers.origin !== 'http://' + authority) {
    return reply(outgoing, 403, 'Cross-origin request.');
  }
  const method = incoming.method;
  const read = method === 'GET' || method === 'HEAD';
  const path = rawPath.endsWith('/') && rawPath !== '/' ? rawPath + 'index.html' : rawPath;
  if (read && path === '/') return reply(outgoing, 302, '', { location: surface.entry });
  const routes = (surface.proxy ?? []).filter(([, pattern]) => matchesRoute(pattern, path));
  if (routes.length) {
    if (routes.some(([verb]) => verb === method)) return forward(incoming, outgoing, origins.backend);
    return reply(outgoing, 405, 'Method not allowed.', { allow: routes.map(([verb]) => verb).join(', ') });
  }
  const link = surface.links?.[path];
  if (read && link) {
    const origin = origins[link] ?? origins.backend;
    if (!origin) return reply(outgoing, 503, 'Destination has no configured origin.');
    const location = new URL(path + (query.length ? '?' + query.join('?') : ''), origin);
    return reply(outgoing, 307, '', { location: location.href });
  }
  if (read && allowedAsset(surface.assets, path)) return staticFile(root, path, incoming, outgoing);
  reply(outgoing, 404, 'Route not found.');
}

function serve(surface, values) {
  const root = realpathSync(staticRoot);
  const port = Number(values.port ?? surface.port);
  if (!Number.isInteger(port) || port < 0 || port > 65535) throw new Error('invalid-port');
  const origins = Object.fromEntries(['backend', 'g2', 'meta'].filter(key => values[key])
    .map(key => [key, loopbackOrigin(values[key])]));
  for (const origin of Object.values(origins)) {
    if (origin.hostname === surface.host && Number(origin.port) === port) throw new Error('origin-points-to-self');
  }
  const server = createServer((req, res) =>
    handleRequest(surface, root, origins, surface.host + ':' + server.address().port, req, res));
  server.once('error', error => { console.error(error.code); process.exitCode = 1; });
  server.listen(port, surface.host, () => console.log(JSON.stringify({
    action: 'ready', surface: surface.name, pid: process.pid, url: 'http://' + surface.host + ':' + server.address().port,
  })));
}

try {
  const { positionals, values } = parseArgs({
    allowPositionals: true,
    options: Object.fromEntries(['out', 'port', 'backend', 'g2', 'meta'].map(name => [name, { type: 'string' }])),
  });
  if (positionals.length !== 1) throw new Error('expected-build-or-serve');
  const surface = readSurface();
  if (positionals[0] === 'build') build(surface, values.out);
  else if (positionals[0] === 'serve') serve(surface, values);
  else throw new Error('expected-build-or-serve');
} catch (error) {
  console.error(error.code ?? error.message);
  process.exitCode = 1;
}
