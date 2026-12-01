(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory;
  else factory(root);
})(typeof globalThis !== 'undefined' ? globalThis : this, function (host) {
  'use strict';
  const banner = host.document.getElementById('nova-guest-banner');
  if (!banner) return;
  const key = 'nova-guest-banner-dismissed';
  let dismissed = false;
  try { dismissed = host.localStorage.getItem(key) === '1'; } catch (_) {}
  const close = host.document.getElementById('nova-guest-banner-close');
  close?.addEventListener('click', () => {
    banner.hidden = true;
    try { host.localStorage.setItem(key, '1'); } catch (_) {}
  });
  if (!dismissed) host.fetch('/demo/nova/config', {credentials: 'same-origin', cache: 'no-store'})
    .then(response => response.ok ? response.json() : null)
    .then(config => { if (config?.enabled === true) banner.hidden = false; })
    .catch(() => { banner.hidden = true; });
});
