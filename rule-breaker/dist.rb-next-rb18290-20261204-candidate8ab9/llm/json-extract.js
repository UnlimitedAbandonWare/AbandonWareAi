"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.extractJson = extractJson;
/** Extract the first JSON object from model output (handles ```json fences and prose around it). */
function extractJson(text) {
    if (!text)
        return { value: null, error: 'empty' };
    const fence = text.match(/```(?:json)?\s*([\s\S]*?)```/);
    const candidates = [fence?.[1], text];
    for (const c of candidates) {
        if (!c)
            continue;
        const s = c.indexOf('{');
        const e = c.lastIndexOf('}');
        if (s >= 0 && e > s) {
            try {
                return { value: JSON.parse(c.slice(s, e + 1)) };
            }
            catch { /* try next */ }
        }
    }
    return { value: null, error: 'no_json_object' };
}
//# sourceMappingURL=json-extract.js.map