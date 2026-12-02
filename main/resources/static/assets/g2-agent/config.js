(function (root) {
  'use strict';
  const STORAGE_KEY = 'awx.g2.byoa.connection.v1';
  const fail = () => ({ok: false, reason: 'INVALID_ENDPOINT'});
  function privateHost(host) {
    const h = host.toLowerCase();
    if (h === 'localhost' || h.endsWith('.localhost') || h.endsWith('.local') || h === '[::1]' || /^\[f[cd][0-9a-f:]+\]$/.test(h)) return true;
    const octets = h.split('.');
    if (octets.length !== 4 || !octets.every(v => /^\d{1,3}$/.test(v) && Number(v) <= 255)) return false;
    const [a, b] = octets.map(Number);
    return a === 10 || a === 127 || (a === 192 && b === 168) || (a === 172 && b >= 16 && b <= 31);
  }
  function validateEndpoint(value) {
    if (typeof value !== 'string' || !value || value.length > 2048 || /[\s\u0000-\u001f\u007f\\?#]/u.test(value) || !/^https?:\/\//i.test(value)) return fail();
    const authority = value.slice(value.indexOf('://') + 3).split('/')[0];
    if (!authority || /[@%]/.test(authority)) return fail();
    const rawPath = value.slice(value.indexOf('://') + 3 + authority.length);
    const supportedPath = rawPath === '/api/chat/sync' || /^(?:\/[A-Za-z0-9._~-]+)*\/v1\/chat\/completions$/.test(rawPath);
    if (!supportedPath || rawPath.split('/').some(segment => segment === '.' || segment === '..')) return fail();
    try {
      const url = new URL(value);
      if (!url.hostname || url.username || url.password || url.search || url.hash || url.pathname !== rawPath || !['https:', 'http:'].includes(url.protocol)) return fail();
      if (url.protocol === 'http:' && !privateHost(url.hostname)) return fail();
      return {ok: true, endpoint: url.href, local: privateHost(url.hostname)};
    } catch { return fail(); }
  }
  function createProfile(name, endpoint) {
    if (typeof name !== 'string' || /[\u0000-\u001f\u007f]/u.test(name)) throw Error('INVALID_NAME');
    const trimmed = name.trim();
    if (!trimmed || trimmed.length > 80) throw Error('INVALID_NAME');
    const result = validateEndpoint(endpoint);
    if (!result.ok) throw Error('INVALID_ENDPOINT');
    return Object.freeze({version: 1, name: trimmed, endpoint: result.endpoint});
  }
  function decodeProfile(raw) {
    if (typeof raw !== 'string' || raw.length > 4096) return null;
    try {
      const value = JSON.parse(raw);
      if (!value || Array.isArray(value) || typeof value !== 'object' || value.version !== 1 || Object.keys(value).sort().join(',') !== 'endpoint,name,version') return null;
      return createProfile(value.name, value.endpoint);
    } catch { return null; }
  }
  function createDraft(origin) {
    if (typeof origin !== 'string') throw Error('INVALID_ORIGIN');
    const url = new URL(origin);
    if (url.origin !== origin) throw Error('INVALID_ORIGIN');
    const result = validateEndpoint(origin + '/api/chat/sync');
    if (!result.ok) throw Error('INVALID_ORIGIN');
    return result.endpoint;
  }
  const api = Object.freeze({STORAGE_KEY, validateEndpoint, createProfile, decodeProfile, createDraft});
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.G2AgentConfig = api;
})(typeof window === 'object' ? window : globalThis);
