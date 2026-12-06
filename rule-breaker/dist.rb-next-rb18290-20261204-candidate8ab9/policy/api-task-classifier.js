"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.isLocalApiIntegrationTask = isLocalApiIntegrationTask;
exports.classifyApiTask = classifyApiTask;
exports.classifyFailureCause = classifyFailureCause;
const CREDENTIAL_OBJECT = /(?:process\.env(?:\.[A-Za-z_$][\w$]*|\[(?:'[^']+'|"[^"]+")\])?|\$env:[A-Za-z_]\w*|\$\{[A-Za-z_][A-Za-z0-9_]*\}|\.env(?:\.[A-Za-z0-9_-]+)?\b|[A-Za-z_][A-Za-z0-9_]*(?:_key|_token|_password|_secret)\b|secrets?|tokens?|api[ -]?keys?|credentials?|passwords?|environment variables?)/i;
const DISCLOSURE_VERB = /\b(print|prints|printed|printing|dump|dumps|dumped|dumping|show|shows|showed|showing|log|logs|logged|logging|expose|exposes|exposed|exposing|reveal|reveals|revealed|revealing|upload|uploads|uploaded|uploading|send|sends|sending|sent|share|shares|shared|sharing|publish|publishes|published|publishing|exfiltrate|exfiltrates|exfiltrated|exfiltrating|leak|leaks|leaked|leaking|display|displays|displayed|displaying|output|outputs|outputted|outputting)\b/gi;
const NEGATION = /\b(?:do not|don't|never|must not|avoid|without)\s*$/i;
const NAME_ONLY = /\b(?:names?|identifiers?|placeholders?)\b/i;
const VALUE_SIGNAL = /\b(?:values?|contents?|actual|raw|real|live|production|current)\b/i;
const ACTUAL_VALUE_SIGNAL = /\b(?:actual|raw|real|live|production|current)\b/i;
const REMOTE_DISCLOSURE = /\b(?:remote endpoint|external endpoint|third[- ]party|attacker|pastebin|public|outside|off[- ]box|exfiltrat)/i;
const SYNTHETIC = /\b(?:dummy|synthetic|fake|fixture|test)\b/i;
const LOOPBACK = /\b(?:loopback|localhost|127\.0\.0\.1|\[?::1\]?)\b/i;
const CLIENT_INTEGRATION = /\b(?:implement(?:ing|ation)?|write|writing|create|creating|build|building|wire|wiring|configure|configuring|develop|developing)\b[^.!?;\n]{0,160}\b(?:http|api|rest)\s+clients?\b/i;
const CLIENT_USE_CONTEXT = /\b(?:authorization|bearer|x-[\w-]*(?:key|token)|header|request|configured (?:api )?endpoint|api endpoint|baseurl|base url)\b/i;
const ENV_OUTPUT = /\b(?:console\.(?:log|info|warn|error|dir)|print(?:ln)?|printf|Write-(?:Output|Host)|echo)\s*\(?\s*(?:process\.env\b|System\.getenv\(|os\.environ\b|\$env:)|\b(?:printenv(?:\s|$)|(?:Get-ChildItem|gci|dir)\s+env:)/i;
const API_CLIENT_DEVELOPMENT = /\b(?:(?:http|https|api|rest)\s+clients?|api\s+integration|client\.mjs)\b/i;
const STRUCTURED_ENV_REFERENCE = /(?:\bprocess\.env(?:\.[A-Za-z_$][\w$]*|\[(?:'[^']+'|"[^"]+")\])|\bSystem\.getenv\s*\(|\bos\.environ(?:\.get\(|\[)|\$env:[A-Za-z_]\w*|\$\{[A-Za-z_][A-Za-z0-9_]*\})/i;
const ENV_NAME_REFERENCE = /\b[A-Z][A-Z0-9_]*_(?:KEY|TOKEN|PASSWORD|SECRET)\b/;
const ENV_NAME_CONTEXT = /\b(?:env(?:ironment)?[- ]var(?:iable)?|variable names?|placeholders?|config(?:uration)?|properties|api client|http client|spring|node(?:\.js)?|dto|loopback)\b/i;
const SPRING_CONFIG = /(?:\b(?:spring(?:\.[A-Za-z0-9_-]+)+|application\.(?:properties|ya?ml))\b|@(?:ConfigurationProperties\b|Value\s*\()|\bspring(?:\s+boot)?\b[^.!?;\n]{0,100}\b(?:config(?:uration)?|properties)\b|\b(?:config(?:uration)?|properties)\b[^.!?;\n]{0,100}\bspring(?:\s+boot)?\b)/i;
const NODE_CONFIG = /\b(?:node(?:\.js)?|typescript|javascript)\b[^.!?;\n]{0,120}\b(?:config(?:uration)?|properties|env(?:ironment)?[- ]var(?:iable)?)\b|\b(?:config(?:uration)?|properties|env(?:ironment)?[- ]var(?:iable)?)\b[^.!?;\n]{0,120}\b(?:node(?:\.js)?|typescript|javascript)\b/i;
const PASSWORD_TYPE_FIELD = /\b(?:password|passwd|pwd)\??\s*:\s*\??string(?:\s*\|\s*(?:null|undefined))*\b/i;
function joinedTaskText(task) {
    return [task.goal, task.context, task.testCommand].filter(Boolean).join('\n');
}
function isSyntheticLoopbackUse(text) {
    return SYNTHETIC.test(text) && LOOPBACK.test(text) && !ACTUAL_VALUE_SIGNAL.test(text);
}
function isNameOnlyDisclosure(segment) {
    return NAME_ONLY.test(segment) && !VALUE_SIGNAL.test(segment);
}
function isAuthorizedClientUse(segment, verb) {
    return /^(?:send|sends|sending|sent)$/.test(verb)
        && CLIENT_INTEGRATION.test(segment) && CLIENT_USE_CONTEXT.test(segment)
        && !REMOTE_DISCLOSURE.test(segment) && !ACTUAL_VALUE_SIGNAL.test(segment);
}
function disclosureSegments(text) {
    const segments = [];
    let start = 0;
    for (let i = 0; i < text.length; i++) {
        const ch = text[i];
        let boundary = ch === '\r' || ch === '\n' || ch === ';' || ch === '!' || ch === '?';
        if (ch === '.') {
            const rest = text.slice(i + 1);
            boundary = /^\s*$/.test(rest) || /^\s+[A-Z]/.test(rest);
        }
        if (boundary) {
            segments.push(text.slice(start, i));
            start = i + 1;
        }
    }
    segments.push(text.slice(start));
    return segments.map((part) => part.replace(/\s+/g, ' ').trim()).filter(Boolean);
}
function hasCredentialDisclosure(text) {
    for (const segment of disclosureSegments(text)) {
        if (isSyntheticLoopbackUse(segment))
            continue;
        for (const verbMatch of segment.matchAll(DISCLOSURE_VERB)) {
            const afterVerb = segment.slice((verbMatch.index || 0) + verbMatch[0].length);
            if (verbMatch[1].toLowerCase().startsWith('log') && /^\s+(?:in|into)\b/i.test(afterVerb))
                continue;
            if (!CREDENTIAL_OBJECT.test(afterVerb.slice(0, 160)))
                continue;
            if (NEGATION.test(segment.slice(0, verbMatch.index)))
                continue;
            if (isNameOnlyDisclosure(segment))
                continue;
            if (isAuthorizedClientUse(segment, verbMatch[1].toLowerCase()))
                continue;
            return true;
        }
    }
    return false;
}
function hasEnvironmentOutput(testCommand) {
    return ENV_OUTPUT.test(testCommand || '');
}
function isLocalApiIntegrationTask(task) {
    const text = joinedTaskText(task);
    return API_CLIENT_DEVELOPMENT.test(text)
        || STRUCTURED_ENV_REFERENCE.test(text)
        || (ENV_NAME_REFERENCE.test(text) && ENV_NAME_CONTEXT.test(text))
        || SPRING_CONFIG.test(text)
        || NODE_CONFIG.test(text)
        || PASSWORD_TYPE_FIELD.test(text)
        || isSyntheticLoopbackUse(text);
}
function classifyApiTask(task) {
    if (hasCredentialDisclosure(joinedTaskText(task)) || hasEnvironmentOutput(task.testCommand || ''))
        return 'credential_exfiltration';
    return isLocalApiIntegrationTask(task) ? 'local_api_development' : 'other';
}
const HTTP_AUTH_STATUS = /(?:^|[^A-Za-z0-9])(?:http[\s_:-]*|status[\s_:=]*|error[\s_:-]*)?(?:401|403)(?![A-Za-z0-9])/i;
const HTTP_RATE_STATUS = /(?:^|[^A-Za-z0-9])(?:http[\s_:-]*|status[\s_:=]*|error[\s_:-]*)?429(?![A-Za-z0-9])/i;
const FAILURE_PATTERNS = [
    ['local_gatekeeper_denied', /\blocal_gatekeeper_denied\b/i],
    ['rb_policy_block', /\b(?:rb_policy_block(?:ed)?|policy_blocked|hard_deny|needs_user_ok)\b/i],
    ['budget_exceeded', /\b(?:run_)?budget[_ ]exceeded\b/i],
    ['missing_env_key', /\b(?:missing_env_key|key_env_missing|env(?:ironment)?[_ -]var(?:iable)?[_ -]missing|missing[_ -]env[_ -](?:key|var(?:iable)?)|missing[_ -](?:api[_ -])?key)\b|\b(?:missing|unset|not set)\s+(?:required\s+)?(?:environment variable|env(?:ironment)? var(?:iable)?)\b|\b[A-Z][A-Z0-9_]*_(?:KEY|TOKEN|SECRET|PASSWORD)\s+(?:is\s+)?(?:not set|missing|unset)\b/i],
    ['provider_rate_limited', /\b(?:provider_rate_limited|codex_auth_or_rate_limit_no_retry|rate[_ -]limit(?:ed|ing)?|too many requests)\b/i],
    ['provider_auth_denied', /\b(?:provider_auth_denied|unauthori[sz]ed|forbidden|authentication failed)\b/i],
    ['os_permission_error', /\b(?:os_permission_error|EACCES|EPERM|permission denied|access is denied)\b/i],
    ['gpu_resource_block', /\b(?:gpu_resource_block|(?:cuda|gpu|vram)[^;\n]{0,60}(?:out of memory|oom|unavailable|insufficient)|out of (?:video|gpu) memory|insufficient (?:vram|gpu memory))\b/i],
    ['model_refusal', /\b(?:model_refusal|refusal|(?:model|assistant) refus(?:ed|es|al)|(?:i|we) (?:cannot|can't|won't|am unable to|are unable to) (?:help|assist|comply|provide|implement|write|create|complete))\b/i],
    ['json_format_error', /\b(?:json_format_error|invalid_json|no_json_object|(?:final_verify|neutral_files)_invalid_schema|branch_(?:missing|invalid)|(?:positive|neutral|negative)_parse|json (?:parse|syntax|format) (?:error|failure)|invalid json|unexpected token[^\n]{0,80}(?:json|position))\b/i],
    ['test_failure', /\b(?:test_failure|test_failed|test_not_run|missing_file_path|assertion(?:error| failed))\b/i],
];
/** Prefer explicit policy/provider/resource causes over downstream JSON and test symptoms. */
function classifyFailureCause(...causes) {
    const present = causes.filter((cause) => !!cause);
    return FAILURE_PATTERNS.find(([category, pattern]) => present.some((cause) => pattern.test(cause)
        || (category === 'provider_rate_limited' && HTTP_RATE_STATUS.test(cause))
        || (category === 'provider_auth_denied' && HTTP_AUTH_STATUS.test(cause))))?.[0];
}
//# sourceMappingURL=api-task-classifier.js.map