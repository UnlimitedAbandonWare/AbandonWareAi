/**
 * Spring backend target resolution for the Next.js BFF.
 *
 * The frontend can run beside either the main Spring service (18180) or the
 * isolated development service (18190). `RAG_BACKEND_URL` remains an operator
 * override, but it is parsed and canonicalized before use so malformed input
 * fails closed instead of becoming a partial fetch URL. When `strictLoopback`
 * is enabled the override must stay on a literal loopback host.
 */

/** Built-in target -> Spring loopback base URL map. */
const SPRING_BACKEND_TARGETS = Object.freeze({
  dev: "http://127.0.0.1:18190",
  main: "http://127.0.0.1:18180"
});

const RUNTIME_ENV = typeof process === "undefined" ? undefined : process.env;

/**
 * Resolves the canonical Spring backend base URL for one deployment target.
 *
 * `env` is dependency-injected for tests and server callers; passing `{}`
 * deliberately ignores `process.env`. A non-empty `RAG_BACKEND_URL` overrides
 * the target default only when it is an absolute http(s) URL without user
 * credentials, a query string, or a fragment. Canonicalization removes trailing
 * slashes, default ports, and non-canonical IP spellings while preserving a
 * configured base path. Misconfiguration throws a `TypeError` with a stable
 * `code` (`unsupported_backend_target`, `invalid_backend_url`, or
 * `non_loopback_backend_url`) and never echoes the raw configured value.
 *
 * @param {object} [options] resolver options.
 * @param {string} [options.target] deployment target: `dev` or `main`.
 * @param {object} [options.env] environment-like object containing `RAG_BACKEND_URL`.
 * @param {boolean} [options.strictLoopback] require the resolved host to be loopback.
 * @returns {string} canonical Spring backend base URL without a trailing slash.
 */
export function resolveSpringBackendTarget({
  target = "main",
  env = RUNTIME_ENV,
  strictLoopback = false
} = {}) {
  const normalizedTarget = typeof target === "string" ? target.trim().toLowerCase() : "";
  const targetDefault = SPRING_BACKEND_TARGETS[normalizedTarget];
  if (!targetDefault) {
    throw configurationError(
      "unsupported_backend_target",
      "Spring backend target must be 'dev' or 'main'"
    );
  }

  const configured = typeof env?.RAG_BACKEND_URL === "string"
    ? env.RAG_BACKEND_URL.trim()
    : "";
  const parsed = parseBackendBaseUrl(configured || targetDefault);
  if (strictLoopback && !isLoopbackHostname(parsed.hostname)) {
    throw configurationError(
      "non_loopback_backend_url",
      "RAG_BACKEND_URL must use a loopback host when strictLoopback is enabled"
    );
  }
  return serializeBackendBaseUrl(parsed);
}

/** Parses one absolute http(s) base URL or throws a redacted configuration error. */
function parseBackendBaseUrl(rawValue) {
  let parsed;
  try {
    parsed = new URL(rawValue);
  } catch {
    throw configurationError("invalid_backend_url", "RAG_BACKEND_URL must be an absolute http(s) URL");
  }
  if ((parsed.protocol !== "http:" && parsed.protocol !== "https:")
      || parsed.username
      || parsed.password
      || parsed.search
      || parsed.hash) {
    throw configurationError(
      "invalid_backend_url",
      "RAG_BACKEND_URL must be an http(s) base URL without credentials, query, or fragment"
    );
  }
  return parsed;
}

/** Returns the canonical base URL, preserving a non-root base path. */
function serializeBackendBaseUrl(parsed) {
  const basePath = parsed.pathname.replace(/\/+$/, "");
  return `${parsed.origin}${basePath}`;
}

/**
 * Literal loopback host check without DNS. WHATWG parsing canonicalizes IPv4
 * and IPv6 literals first, so numeric loopback spellings such as `127.1` or
 * `2130706433` arrive here as ordinary four-octet IPv4 addresses.
 */
function isLoopbackHostname(hostname) {
  const host = hostname.trim().toLowerCase().replace(/^\[(.*)\]$/, "$1");
  if (host === "localhost" || host.endsWith(".localhost")) return true;
  if (host === "::1") return true;
  if (/^::ffff:7f[0-9a-f]{2}:/.test(host)) return true;
  if (!/^127(?:\.\d{1,3}){3}$/.test(host)) return false;
  return host.split(".").every((octet) => Number(octet) <= 255);
}

/** Creates a stable typed error without embedding the rejected configuration. */
function configurationError(code, message) {
  const error = new TypeError(message);
  error.code = code;
  return error;
}
