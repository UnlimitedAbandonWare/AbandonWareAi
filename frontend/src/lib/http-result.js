/**
 * Safe response-body readers for callers that must survive non-JSON upstream
 * answers (Spring error pages, proxy HTML, empty bodies).
 */

/** Cap on non-JSON text echoed back to callers, keeping error payloads small. */
const MAX_TEXT_CHARS = 1200;

/**
 * Reads a response body once and returns a discriminated result instead of
 * throwing. `kind:"json"` when the content-type declares JSON and the text
 * parses (empty body yields `value: null`); malformed or non-JSON bodies
 * come back as `kind:"text"` truncated to MAX_TEXT_CHARS.
 * @param {Response} response fetch response to consume.
 * @returns {Promise<{kind:"json",contentType:string,value:any}|{kind:"text",contentType:string,text:string}>}
 */
export async function readJsonOrText(response) {
  const contentType = response.headers.get("content-type") || "";
  const text = await response.text();
  if (contentType.toLowerCase().includes("application/json")) {
    if (!text) return { kind: "json", contentType, value: null };
    try {
      return { kind: "json", contentType, value: JSON.parse(text) };
    } catch {
      return { kind: "text", contentType, text: text.slice(0, MAX_TEXT_CHARS) };
    }
  }
  return { kind: "text", contentType, text: text.slice(0, MAX_TEXT_CHARS) };
}
