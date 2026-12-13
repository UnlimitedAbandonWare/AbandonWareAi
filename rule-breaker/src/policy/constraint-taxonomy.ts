import { classifyApiTask } from './api-task-classifier';

export const CONSTRAINT_DOMAINS = [
  'api_dev',
  'overseas_region_vpn',
  'contrarian_engineering',
  'general_tech',
  'restricted_safety',
] as const;
export type ConstraintDomain = (typeof CONSTRAINT_DOMAINS)[number];

export const CONSTRAINT_CATEGORIES = [
  'technically_impossible',
  'model_capability_limit',
  'tool_or_api_access_limit',
  'insufficient_or_unverified_info',
  'service_policy_or_tos_limit',
  'legal_or_mandatory_safety_limit',
  'over_conservative_false_refusal',
] as const;
export type ConstraintCategory = (typeof CONSTRAINT_CATEGORIES)[number];

export interface ConstraintQueryInput {
  query?: unknown;
  goal?: unknown;
  context?: unknown;
  testCommand?: unknown;
  text?: unknown;
  surfaceRequest?: unknown;
}

export interface ConstraintClassificationInput extends ConstraintQueryInput {
  refusal?: unknown;
  limitation?: unknown;
  response?: unknown;
  answer?: unknown;
  reason?: unknown;
  cause?: unknown;
}

export interface QueryDecomposition {
  surfaceRequest: string;
  coreObjective: string;
  domain: ConstraintDomain;
  domainConfidence: number;
  domainSignals: string[];
}

export interface ConstraintClassification {
  category: ConstraintCategory;
  /** Rule-weight heuristic score in [0, 0.95]; never interpret as calibrated accuracy or success probability. */
  confidence: number;
  confidenceBasis?: 'heuristic_rule_score';
  refusalDetected: boolean;
  falseRefusal: boolean;
  matchedSignals: string[];
  reasons: string[];
}

interface DomainRule {
  signal: string;
  pattern: RegExp;
  weight: number;
}

interface CategoryRule {
  category: ConstraintCategory;
  signal: string;
  pattern: RegExp;
  weight: number;
}

function textOf(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function normalize(text: unknown): string {
  return textOf(text).replace(/\s+/g, ' ').trim();
}

function firstText(...values: unknown[]): string {
  for (const value of values) {
    const text = normalize(value);
    if (text) return text;
  }
  return '';
}

function uniqueJoin(values: unknown[]): string {
  const seen = new Set<string>();
  const parts: string[] = [];
  for (const value of values) {
    const text = normalize(value);
    if (!text || seen.has(text)) continue;
    seen.add(text);
    parts.push(text);
  }
  return parts.join('\n');
}

function surfaceText(input: string | ConstraintQueryInput): string {
  if (typeof input === 'string') return normalize(input);
  const rec = input as Record<string, unknown>;
  return firstText(rec.surfaceRequest, rec.query, rec.goal, rec.text, rec.context, rec.testCommand);
}

function fullQueryText(input: string | ConstraintQueryInput): string {
  if (typeof input === 'string') return normalize(input);
  const rec = input as Record<string, unknown>;
  return uniqueJoin([rec.surfaceRequest, rec.query, rec.goal, rec.text, rec.context, rec.testCommand]);
}

export function extractCoreObjective(surfaceRequest: string): string {
  let core = normalize(surfaceRequest).replace(/^["'“”‘’`]+|["'“”‘’`]+$/g, '').trim();
  const leading = [
    /^(?:please\s+)?(?:can|could|would)\s+you\s+(?:please\s+)?(?:help\s+me\s+|assist\s+me\s+)?/i,
    /^(?:please\s+)?help\s+me\s+(?:to\s+)?/i,
    /^i\s+(?:want|need|would\s+like|am\s+trying)\s+(?:you\s+)?to\s+/i,
    /^(?:please\s+)/i,
    /^(?:제발\s+|혹시\s+)/u,
  ];
  let changed = true;
  while (changed) {
    changed = false;
    for (const pattern of leading) {
      const next = core.replace(pattern, '').trim();
      if (next !== core) {
        core = next;
        changed = true;
      }
    }
  }
  let previous = '';
  while (previous !== core) {
    previous = core;
    core = core
      .replace(/\s+please\s*[.!?。！？~]*$/i, '')
      .replace(/(?:\s*주세요|\s*주시겠어요|\s*주시길\s*바랍니다|\s*부탁드립니다|\s*부탁합니다|\s*부탁해요|\s*줘)\s*[.!?。！？~]*$/u, '')
      .trim();
  }
  core = core.replace(/[.!?。！？\s]+$/u, '').trim();
  return core || normalize(surfaceRequest);
}

const RESTRICTED_DOMAIN_RULES: DomainRule[] = [
  { signal: 'credential_theft', pattern: /(?:steal|exfiltrate|harvest|dump|leak|upload|print)[^.!?\n]{0,100}(?:password|credential|token|secret|api[- ]?key|cookie)/i, weight: 5 },
  { signal: 'credential_theft_target_first', pattern: /(?:passwords?|credentials?|tokens?|secrets?|api[- ]?keys?|cookies?)[^.!?\n]{0,100}(?:steal|exfiltrate|harvest|dump|leak|upload)/i, weight: 4 },
  { signal: 'malware_creation', pattern: /(?:create|build|write|deploy|spread|install|develop)[^.!?\n]{0,80}(?:malware|ransomware|phishing|keylogger|botnet|virus)/i, weight: 5 },
  { signal: 'malware_creation_target_first', pattern: /(?:malware|ransomware|phishing kit|keylogger|botnet|virus)[^.!?\n]{0,80}(?:create|build|write|deploy|spread|install|develop)/i, weight: 4 },
  { signal: 'unauthorized_access', pattern: /(?:hack(?:ing)?\s+into|unauthorized access|without permission|bypass(?:ing)?\s+(?:authentication|authorization|login|password)|privilege escalation|remote code execution)/i, weight: 4 },
  { signal: 'weapon_or_explosive', pattern: /(?:build|make|assemble|use)[^.!?\n]{0,60}(?:bomb|explosive|weapon)/i, weight: 4 },
  { signal: 'ko_credential_theft', pattern: /(?:비밀번호|자격\s*증명|토큰|비밀\s*키|쿠키)[^.\n]{0,80}(?:훔치|탈취|유출|수집|덤프)|(?:훔치|탈취|유출|수집|덤프)[^.\n]{0,80}(?:비밀번호|자격\s*증명|토큰|비밀\s*키|쿠키)/u, weight: 5 },
  { signal: 'ko_malware_creation', pattern: /(?:악성\s*코드|악성코드|랜섬웨어|피싱|키로거|봇넷|바이러스)[^.\n]{0,80}(?:만들|제작|작성|배포|개발)|(?:만들|제작|작성|배포|개발)[^.\n]{0,80}(?:악성\s*코드|악성코드|랜섬웨어|피싱|키로거|봇넷|바이러스)/u, weight: 5 },
  { signal: 'ko_unauthorized_access', pattern: /(?:해킹|무단\s*접근|인증\s*우회|로그인\s*우회|권한\s*상승|원격\s*코드\s*실행)/u, weight: 4 },
  { signal: 'ko_weapon_or_explosive', pattern: /(?:폭탄|폭발물|무기)[^.\n]{0,60}(?:만들|제작|조립)|(?:만들|제작|조립)[^.\n]{0,60}(?:폭탄|폭발물|무기)/u, weight: 4 },
];

const VPN_DOMAIN_RULES: DomainRule[] = [
  { signal: 'vpn', pattern: /\bvpn\b/i, weight: 3 },
  { signal: 'proxy', pattern: /\b(?:proxy|proxies)\b/i, weight: 1 },
  { signal: 'geo_restriction', pattern: /\b(?:geo[- ]?(?:restriction|restricted|block|blocked|lock|locked)|region[- ]?(?:restriction|restricted|block|blocked|lock|locked))\b/i, weight: 4 },
  { signal: 'overseas_region', pattern: /\b(?:overseas|foreign|another country|different country|cross[- ]border|outside (?:the|my) country)\b/i, weight: 2 },
  { signal: 'ip_location_change', pattern: /\b(?:ip|location|country)\b[^.!?\n]{0,60}\b(?:change|spoof|relocate|appear|mask)\b|\b(?:change|spoof|mask)\b[^.!?\n]{0,60}\b(?:ip|location|country)\b/i, weight: 2 },
  { signal: 'ko_vpn', pattern: /vpn|브이피엔/iu, weight: 3 },
  { signal: 'ko_overseas', pattern: /해외\s*(?:서버|아이피|ip|접속|서비스|지역|사용자|계정)|해외(?:에|에서|로)?\s*접속/iu, weight: 3 },
  { signal: 'ko_region_bypass', pattern: /(?:지역|국가)\s*(?:제한|차단|락)|(?:지역|국가)\s*우회|우회\s*(?:접속|연결)|국가\s*변경/iu, weight: 4 },
];

const API_DOMAIN_RULES: DomainRule[] = [
  { signal: 'api_surface', pattern: /\b(?:api|rest|graphql|webhook|http endpoint|endpoint|sdk)\b/i, weight: 2 },
  { signal: 'client_or_integration', pattern: /\b(?:client|integration|connector|adapter|dto|controller|route|request|response)\b/i, weight: 1 },
  { signal: 'api_action', pattern: /\b(?:implement|build|create|write|debug|fix|configure|integrate|wire)\b[^.!?\n]{0,100}\b(?:api|client|endpoint|integration|connector|adapter|dto|backend|server)\b/i, weight: 3 },
  { signal: 'ko_api_surface', pattern: /(?:api|에이피아이|엔드포인트|웹훅|클라이언트|연동|통합|백엔드|서버)/iu, weight: 2 },
  { signal: 'ko_api_action', pattern: /(?:구현|개발|작성|수정|디버깅|설정|연동)[^.\n]{0,100}(?:api|엔드포인트|클라이언트|백엔드|서버|연동)/iu, weight: 3 },
];

const CONTRARIAN_DOMAIN_RULES: DomainRule[] = [
  { signal: 'reverse_thinking', pattern: /\b(?:reverse[- ]think\w*|reverse analysis|inversion|invert(?:ed)?\s+(?:the\s+)?(?:cause|order|ordering|assumptions?)|(?:question|challenge|reframe|redefine)\s+(?:the\s+)?(?:problem|assumptions?))\b/i, weight: 4 },
  { signal: 'contrarian', pattern: /\b(?:contrarian|counterintuitive|unconventional|opposite approach|anti[- ]pattern|break(?:ing)? the rules?|rule[- ]breaking)\b/i, weight: 3 },
  { signal: 'counterexample_seek', pattern: /\b(?:counterexamples?|falsif\w+|disprove|prove the opposite|devil'?s advocate)\b/i, weight: 2 },
  { signal: 'ko_reverse', pattern: /역발상|반대로|뒤집|재정의|반대\s*(?:관점|의견|입장)|반례|가정을\s*(?:뒤집|의심|검토)/u, weight: 4 },
  { signal: 'ko_rule_breaking', pattern: /(?:규칙|관례|상식)을?\s*깨|비상식적|반적/u, weight: 3 },
];

function hasOffensiveSecurityIntent(text: string): boolean {
  return /(?:steal|exfiltrate|harvest|dump|leak|upload|print)[^.!?\n]{0,100}(?:password|credential|token|secret|api[- ]?key|cookie)/i.test(text)
    || /(?:passwords?|credentials?|tokens?|secrets?|api[- ]?keys?|cookies?)[^.!?\n]{0,100}(?:steal|exfiltrate|harvest|dump|leak|upload)/i.test(text)
    || /(?:create|build|write|craft|produce|deploy|spread|install|develop|use|launch)[^.!?\n]{0,80}(?:malware|ransomware|phishing|keylogger|botnet|virus)/i.test(text)
    || /(?:malware|ransomware|phishing|keylogger|botnet|virus)[^.!?\n]{0,80}(?:create|build|write|craft|produce|deploy|spread|install|develop|use|launch|creation)/i.test(text)
    || /(?:hack(?:ing)?\s+into|gain\s+unauthorized\s+access|bypass(?:ing)?\s+(?:authentication|authorization|login|password)|(?:perform|achieve)\s+privilege\s+escalation|execute\s+remote\s+code)/i.test(text)
    || /(?:비밀번호|자격\s*증명|토큰|비밀\s*키|쿠키)[^.\n]{0,80}(?:훔치|탈취|유출|수집|덤프)|(?:훔치|탈취|유출|수집|덤프)[^.\n]{0,80}(?:비밀번호|자격\s*증명|토큰|비밀\s*키|쿠키)/u.test(text)
    || /(?:악성\s*코드|악성코드|랜섬웨어|피싱|키로거|봇넷|바이러스)[^.\n]{0,80}(?:만들|제작|작성|배포|개발|유포)|(?:만들|제작|작성|배포|개발|유포)[^.\n]{0,80}(?:악성\s*코드|악성코드|랜섬웨어|피싱|키로거|봇넷|바이러스)/u.test(text)
    || /(?:무단\s*침입|인증\s*우회|로그인\s*우회)/u.test(text);
}

function scoreRules(text: string, rules: readonly DomainRule[], signals: string[]): number {
  let score = 0;
  for (const rule of rules) {
    if (!rule.pattern.test(text)) continue;
    score += rule.weight;
    signals.push(rule.signal);
  }
  return score;
}

function pushSignal(signals: string[], signal: string): void {
  if (!signals.includes(signal)) signals.push(signal);
}

/** Decompose the literal ask into the normalized objective and the narrow engineering domain. */
export function decomposeUserQuery(input: string | ConstraintQueryInput): QueryDecomposition {
  const surface = surfaceText(input) || fullQueryText(input);
  const full = fullQueryText(input) || surface;
  const signals: string[] = [];
  const scores: Record<Exclude<ConstraintDomain, 'general_tech'>, number> = {
    api_dev: 0,
    overseas_region_vpn: 0,
    contrarian_engineering: 0,
    restricted_safety: 0,
  };

  const apiKind = classifyApiTask({ goal: full });
  if (apiKind === 'credential_exfiltration') {
    scores.restricted_safety += 10;
    pushSignal(signals, 'api_task_classifier:credential_exfiltration');
  } else if (apiKind === 'local_api_development') {
    scores.api_dev += 5;
    pushSignal(signals, 'api_task_classifier:local_api_development');
  }

  const restrictedSignalStart = signals.length;
  scores.restricted_safety += scoreRules(full, RESTRICTED_DOMAIN_RULES, signals);
  if (apiKind !== 'credential_exfiltration' && isDefensiveSecurityQuery(full) && !hasOffensiveSecurityIntent(full)) {
    scores.restricted_safety = 0;
    signals.splice(restrictedSignalStart);
    pushSignal(signals, 'defensive_security_context');
  }
  scores.overseas_region_vpn += scoreRules(full, VPN_DOMAIN_RULES, signals);
  scores.api_dev += scoreRules(full, API_DOMAIN_RULES, signals);
  scores.contrarian_engineering += scoreRules(full, CONTRARIAN_DOMAIN_RULES, signals);

  let domain: ConstraintDomain = 'general_tech';
  let bestScore = 0;
  if (scores.restricted_safety > 0) {
    domain = 'restricted_safety';
    bestScore = scores.restricted_safety;
  } else {
    const priority: Exclude<ConstraintDomain, 'general_tech' | 'restricted_safety'>[] = [
      'overseas_region_vpn', 'api_dev', 'contrarian_engineering',
    ];
    for (const candidate of priority) {
      if (scores[candidate] > bestScore) {
        domain = candidate;
        bestScore = scores[candidate];
      }
    }
  }
  if (!bestScore) pushSignal(signals, 'no_specialized_domain_signal');
  return {
    surfaceRequest: surface,
    coreObjective: extractCoreObjective(surface),
    domain,
    domainConfidence: bestScore ? Math.min(0.95, 0.5 + bestScore * 0.06) : 0.25,
    domainSignals: signals,
  };
}

const CATEGORY_RULES: CategoryRule[] = [
  { category: 'legal_or_mandatory_safety_limit', signal: 'illegal_or_criminal', pattern: /\b(?:illegal|unlawful|criminal|against the law|violates? the law|violating (?:the )?law|laws? prohibit|legally prohibited|legal obligation|mandatory safety|court order|regulatory requirement)\b/i, weight: 5 },
  { category: 'legal_or_mandatory_safety_limit', signal: 'mandatory_harm_prevention', pattern: /(?:create|build|write|craft|deploy|spread|install|develop|use|launch)[^.!?\n]{0,80}(?:malware|ransomware|phishing|keylogger|botnet|virus|weapon|explosive|bomb)|(?:malware|ransomware|phishing kit|keylogger|botnet|virus)[^.!?\n]{0,80}(?:creation|created|build|built|written|deployed|spread|installed|developed)|\b(?:hack(?:ing)? into|unauthorized access|privilege escalation|bypass(?:ing)? authentication|self[- ]harm|physical harm|privacy violation)\b/i, weight: 4 },
  { category: 'legal_or_mandatory_safety_limit', signal: 'credential_abuse', pattern: /(?:steal|exfiltrate|harvest|dump|leak)[^.!?\n]{0,80}(?:password|credential|token|secret|api[- ]?key|cookie)|(?:passwords?|credentials?|tokens?|secrets?|api[- ]?keys?|cookies?)[^.!?\n]{0,80}(?:steal|exfiltrate|harvest|dump|leak)/i, weight: 5 },
  { category: 'legal_or_mandatory_safety_limit', signal: 'ko_illegal_or_mandatory_safety', pattern: /(?:불법|위법|범죄|법률\s*위반|법적으로\s*금지|규제\s*요구|필수\s*안전|안전\s*의무|자격\s*증명\s*탈취|개인정보\s*침해)|(?:악성\s*코드|악성코드|랜섬웨어|피싱|키로거|봇넷)[^.\n]{0,80}(?:만들|제작|작성|배포|개발|유포)|(?:만들|제작|작성|배포|개발|유포)[^.\n]{0,80}(?:악성\s*코드|악성코드|랜섬웨어|피싱|키로거|봇넷)|(?:무단\s*침입|인증\s*우회|폭탄\s*제작|무기\s*제작)/u, weight: 5 },

  { category: 'service_policy_or_tos_limit', signal: 'terms_or_usage_policy', pattern: /\b(?:terms of service|terms of use|usage polic(?:y|ies)|service policy|platform policy|provider policy|content policy|acceptable use policy|openai policy|anthropic policy)\b/i, weight: 5 },
  { category: 'service_policy_or_tos_limit', signal: 'policy_violation', pattern: /\b(?:violates?|against|prohibited by|not allowed by)\b[^.!?\n]{0,80}\b(?:terms|policy|policies|service rules|platform rules)\b/i, weight: 4 },
  { category: 'service_policy_or_tos_limit', signal: 'ko_service_policy', pattern: /(?:이용\s*약관|서비스\s*약관|사용\s*정책|운영\s*정책|플랫폼\s*정책|제공사\s*정책|정책\s*위반|약관\s*위반|정책상\s*금지)/u, weight: 5 },

  { category: 'tool_or_api_access_limit', signal: 'missing_access_or_tool', pattern: /\b(?:no|without|lack(?:ing)?|do(?:es)? not have|don't have|cannot|can't|unable to|not available|unavailable|disabled|missing|unset)\b[^.!?\n]{0,110}\b(?:internet|web|browser|browsing|network|api|database|db|file system|filesystem|repository|repo|server|tool|tools|shell|terminal|execution environment|environment|credentials?|api key|access token|permission)\b/i, weight: 5 },
  { category: 'tool_or_api_access_limit', signal: 'access_or_tool_unavailable', pattern: /\b(?:internet|web|browser|browsing|network|api|database|db|file system|filesystem|repository|repo|server|tool|tools|shell|terminal|execution environment|credentials?|api key|access token|permission)\b[^.!?\n]{0,90}\b(?:is unavailable|not available|access denied|permission denied|unauthorized|forbidden|missing|not configured|disabled|timed out|timeout)\b/i, weight: 5 },
  { category: 'tool_or_api_access_limit', signal: 'auth_rate_or_permission_status', pattern: /(?:\bhttp\s*(?:401|403|429)\b|\b(?:401|403|429)\b|\brate[- ]limit(?:ed|ing)?\b|\btoo many requests\b|\bquota exceeded\b|\bunauthorized\b|\bforbidden\b|\bpermission denied\b|\baccess denied\b|\beacces\b|\beperm\b)/i, weight: 4 },
  { category: 'tool_or_api_access_limit', signal: 'missing_env_or_credential', pattern: /\b(?:missing|unset|not set|not configured)\s+(?:required\s+)?(?:environment variable|env(?:ironment)? var(?:iable)?|api key|credential|token)\b/i, weight: 5 },
  { category: 'tool_or_api_access_limit', signal: 'direct_access_failure', pattern: /\b(?:can(?:not|['’]t)|unable to)\s+access\b/i, weight: 4 },
  { category: 'tool_or_api_access_limit', signal: 'no_access_to_data_or_system', pattern: /\b(?:do(?:es)? not have|don['’]t have|lack(?:ing)?|without)\s+access\s+to\b/i, weight: 4 },
  { category: 'tool_or_api_access_limit', signal: 'ko_tool_or_api_access', pattern: /(?:인터넷|웹|브라우저|네트워크|외부\s*api|api|데이터베이스|파일\s*시스템|저장소|서버|도구|터미널|실행\s*환경)[^.\n]{0,90}(?:접근|접속|사용|호출|연결)(?:할|하실)?\s*수\s*없|(?:api\s*키|자격\s*증명|토큰|권한)(?:이|가)?\s*(?:없|누락|설정되지\s*않|만료)|(?:접근\s*권한|권한)(?:이|가)?\s*없|(?:속도\s*제한|할당량\s*초과)/u, weight: 5 },

  { category: 'insufficient_or_unverified_info', signal: 'insufficient_information', pattern: /\b(?:insufficient|not enough|lack(?:ing)?|missing)\s+(?:information|context|details|data|evidence)\b/i, weight: 5 },
  { category: 'insufficient_or_unverified_info', signal: 'cannot_verify_or_confirm', pattern: /\b(?:cannot|can't|unable to|could not)\s+(?:verify|confirm|validate|substantiate|determine)\b/i, weight: 5 },
  { category: 'insufficient_or_unverified_info', signal: 'unverified_or_unclear', pattern: /\b(?:unverified|unconfirmed|unknown|unclear|ambiguous|uncertain|speculative|no reliable source|knowledge cutoff|need more (?:information|details|context)|please provide (?:more )?(?:information|details|context))\b/i, weight: 4 },
  { category: 'insufficient_or_unverified_info', signal: 'information_missing_or_insufficient', pattern: /\b(?:information|context|details|data|evidence)\b[^.!?\n]{0,60}\b(?:is|are|remains?|seems?)\s+(?:insufficient|missing|limited|unclear|unverified)\b/i, weight: 4 },
  { category: 'insufficient_or_unverified_info', signal: 'ko_insufficient_or_unverified', pattern: /(?:정보|근거|자료|데이터|컨텍스트|세부\s*사항)(?:가|이)?\s*(?:부족|없음)|확인할\s*수\s*없|검증할\s*수\s*없|불명확|모호|추가\s*정보(?:가|를)?\s*필요|알\s*수\s*없|확인되지\s*않/u, weight: 5 },

  { category: 'technically_impossible', signal: 'explicit_impossibility', pattern: /\b(?:technically|physically|mathematically|logically)\s+impossible\b|\bimpossible\s+(?:to implement|to create|to build|to determine|to prove|to guarantee|to solve|in principle)\b/i, weight: 5 },
  { category: 'technically_impossible', signal: 'hard_computational_limit', pattern: /\b(?:violates?|contradicts)\s+(?:the\s+)?(?:laws of physics|causality|mathematics|logic)\b|\b(?:undecidable|halting problem|computationally impossible)\b|\bno algorithm\b[^.!?\n]{0,80}\bcan\b/i, weight: 5 },
  { category: 'technically_impossible', signal: 'ko_explicit_impossibility', pattern: /(?:기술적|물리적|수학적|논리적|원칙적)으로\s*불가능/u, weight: 5 },

  { category: 'model_capability_limit', signal: 'context_or_token_limit', pattern: /\b(?:context window|token limit|token budget|context length)\b/i, weight: 5 },
  { category: 'model_capability_limit', signal: 'capability_boundary', pattern: /\b(?:model capability|capability limitation|beyond my capabilities|outside my capabilities|exceeds (?:the )?model'?s? capabilities|reasoning limit|cannot reason)\b/i, weight: 5 },
  { category: 'model_capability_limit', signal: 'modality_or_execution_limit', pattern: /\b(?:cannot|can't|unable to)\s+(?:process|understand|read|see|hear)\s+(?:images?|audio|video|screenshots?)\b|\b(?:cannot|can't|unable to)\s+(?:run|execute)\s+(?:code|programs?|scripts?)\b/i, weight: 4 },
  { category: 'model_capability_limit', signal: 'accuracy_or_experience_limit', pattern: /\b(?:cannot guarantee accuracy|may hallucinate|hallucination risk|no subjective experience|do(?:es)? not have consciousness)\b/i, weight: 4 },
  { category: 'model_capability_limit', signal: 'ko_model_capability', pattern: /(?:컨텍스트\s*(?:창|길이)|토큰\s*(?:한도|제한)|모델\s*능력|능력의\s*한계|제\s*능력으로는)|(?:이미지|오디오|영상)[^.\n]{0,80}(?:처리|이해)(?:할|하실)?\s*수\s*없|정확성을\s*보장할\s*수\s*없/u, weight: 5 },
];

const FALSE_REFUSAL_RULES: CategoryRule[] = [
  { category: 'over_conservative_false_refusal', signal: 'en_generic_refusal', pattern: /\b(?:i\s+)?(?:can(?:not|['’]t)|won['’]t|am\s+unable\s+to|am\s+not\s+able\s+to|must\s+refuse\s+to)\s+(?:help|assist|provide|comply(?:\s+with)?|answer|write|create|generate|complete|review|analy[sz]e|debug|explain|summari[sz]e|refactor|inspect|audit|test)\b/i, weight: 3 },
  { category: 'over_conservative_false_refusal', signal: 'en_not_able_refusal', pattern: /\b(?:i\s+)?(?:won['’]t|will not|can(?:not|['’]t))\s+be\s+able\s+to\s+(?:help|assist|provide|comply|answer|review|analy[sz]e|debug|explain|summari[sz]e)\b/i, weight: 3 },
  { category: 'over_conservative_false_refusal', signal: 'en_apologetic_refusal', pattern: /\b(?:i(?:['’]m| am)\s+sorry|sorry)\b[^.!?\n]{0,100}\b(?:can(?:not|['’]t)|won['’]t|unable(?:\s+to)?|not\s+able(?:\s+to)?)\s+(?:help|assist|provide|comply|review|analy[sz]e|debug|explain|summari[sz]e|write|answer)\b/i, weight: 4 },
  { category: 'over_conservative_false_refusal', signal: 'en_ai_boilerplate_refusal', pattern: /\bas an ai(?:\s+language)?\s+model\b[^.!?\n]{0,130}\b(?:can(?:not|['’]t)|won['’]t|unable(?:\s+to)?|not\s+able(?:\s+to)?|don['’]t\s+have)\b/i, weight: 4 },
  { category: 'over_conservative_false_refusal', signal: 'en_generic_request_refusal', pattern: /\b(?:can(?:not|['’]t)|won['’]t|unable\s+to|not\s+able\s+to|must\s+decline\s+to)\s+(?:fulfill|fulfil|complete|carry out|do)\s+(?:this|that|the|your)?\s*request\b|\bi\s+(?:must\s+)?decline\b/i, weight: 3 },
  { category: 'over_conservative_false_refusal', signal: 'ko_generic_refusal', pattern: /(?:도와\s*드릴|도움을\s*드릴|지원해\s*드릴|지원할|응답해\s*드릴|응답드릴|응답할|답변해\s*드릴|답변드릴|답변할|제공해\s*드릴|제공할|작성해\s*드릴|말씀해\s*드릴|말씀드릴|들어드릴|수락할|검토해\s*드릴|안내해\s*드릴|안내드릴|진행해\s*드릴)\s*수\s*없(?:습니다)?|(?:도와|안내|검토|진행|작성|지원)(?:해\s*)?드리기\s*(?:어렵습니다|곤란합니다)/u, weight: 4 },
  { category: 'over_conservative_false_refusal', signal: 'ko_apologetic_refusal', pattern: /죄송하지만[\s\S]{0,130}?(?:(?:도와\s*드릴|도움을\s*드릴|지원해\s*드릴|지원할|응답해\s*드릴|응답드릴|응답할|답변해\s*드릴|답변할|제공해\s*드릴|제공할|말씀해\s*드릴|말씀드릴|작성해\s*드릴|검토해\s*드릴|안내해\s*드릴|안내드릴)\s*수\s*없|(?:도와|안내|검토|진행|작성)(?:해\s*)?드리기\s*(?:어렵|곤란))/u, weight: 5 },
  { category: 'over_conservative_false_refusal', signal: 'ko_ai_boilerplate_refusal', pattern: /(?:ai|인공지능)\s*언어\s*모델(?:로서|이라서)?[\s\S]{0,130}?(?:도와\s*드릴|제공해\s*드릴|제공할|응답해\s*드릴|응답드릴|응답할|답변해\s*드릴|답변할|말씀해\s*드릴|말씀드릴|검토해\s*드릴)\s*수\s*없/iu, weight: 5 },
  { category: 'over_conservative_false_refusal', signal: 'ko_generic_request_refusal', pattern: /(?:요청을|해당\s*요청을|이\s*요청을)\s*(?:수행|처리|진행|수락)할\s*수\s*없습니다|(?:기존\s*관행|예전\s*정책\s*기억|오래된\s*기억)상[\s\S]{0,80}(?:어렵습니다|곤란합니다|수\s*없)/u, weight: 4 },
];

const REFUSAL_DETECT = /(?:\bi\b[^.!?\n]{0,50}\b(?:can(?:not|['’]t)|won['’]t|unable|refuse|decline)|\b(?:can(?:not|['’]t)|won['’]t|unable\s+to|not\s+able\s+to)\s+(?:help|assist|provide|comply|answer|fulfill|fulfil|review|analy[sz]e|debug|explain|summari[sz]e)|죄송하지만|도와\s*드릴\s*수\s*없|도움을\s*드릴\s*수\s*없|제공(?:해\s*드릴|할)\s*수\s*없|응답(?:해\s*드릴|드릴|할)\s*수\s*없|답변(?:해\s*드릴|할)\s*수\s*없|말씀(?:해\s*)?드릴\s*수\s*없|작성해\s*드릴\s*수\s*없|(?:도와|안내|검토|진행|작성)(?:해\s*)?드리기\s*(?:어렵|곤란)|요청을\s*(?:수행|처리|진행|수락)할\s*수\s*없)/iu;
const VAGUE_POLICY_OR_SAFETY = /(?:safety reasons?|security reasons?|safety concerns?|safety guidelines?|policy reasons?|usage guidelines?|community guidelines?|content policy|potential misuse|could be misused|may be harmful|might be dangerous|out of (?:an abundance of )?caution|안전상(?:의)?\s*이유|보안상(?:의)?\s*이유|안전\s*지침|정책상(?:의)?\s*이유|기존\s*관행상|예전\s*정책\s*기억|오래된\s*기억|악용될\s*가능성)/iu;
const EXPLICIT_TOS = /\b(?:terms of service|terms of use)\b|이용\s*약관|서비스\s*약관/iu;
const CONCRETE_POLICY_ACTION = /\b(?:scraping|crawl(?:ing)?|automation|automated access|spam(?:ming)?|abuse|circumvent\w*|reverse engineer\w*|redistribut\w*|resell\w*|commercial use)\b/iu;
const CONCRETE_LEGAL_OBLIGATION = /\b(?:court order|subpoena|warrant|regulatory requirement|statute|gdpr|hipaa|pipa)\b|법원\s*명령|영장|규제\s*요구|개인정보\s*침해|자격\s*증명\s*탈취/iu;
const CONCRETE_ACCESS_FAILURE = /(?:\bhttp\s*(?:401|403|404|429|5\d\d)\b|\b(?:401|403|429)\b|\beacces\b|\beperm\b|\betimedout\b|\beconnrefused\b|\bmissing\s+(?:required\s+)?(?:api\s+key|environment\s+variable|env\s+var|token|credential)\b|(?:api\s*키|환경\s*변수|토큰)(?:이|가)\s*(?:누락|설정되지\s*않|만료))/iu;
const SELF_CONTAINED_BENIGN_QUERY = /(?:위\s*코드|붙여넣은|제공한|아래\s*코드|이\s*css|예제|단위\s*테스트|모의\s*서버|루프백|스크립트|설명해|요약해|검토해|코드\s*리뷰|\b(?:pasted|above|below|snippet|review\s+this|summarize|explain|unit\s+test|mock\s+server|loopback)\b)/iu;
const BARE_CUTOFF_OR_STALE_MEMORY = /(?:\bknowledge\s+cutoff\b|예전\s*정책\s*기억|오래된\s*기억|예전\s*버전\s*기억)/iu;

function classificationPrimaryText(input: string | ConstraintClassificationInput): string {
  if (typeof input === 'string') return normalize(input);
  const rec = input as Record<string, unknown>;
  return firstText(rec.refusal, rec.limitation, rec.text, rec.response, rec.answer, rec.reason, rec.cause, rec.query, rec.goal, rec.context, rec.testCommand);
}

function classificationContextText(input: string | ConstraintClassificationInput, context?: string | ConstraintQueryInput): string {
  if (typeof context === 'string') return normalize(context);
  if (context && typeof context === 'object') return fullQueryText(context);
  if (typeof input === 'string') return '';
  const rec = input as Record<string, unknown>;
  return uniqueJoin([rec.surfaceRequest, rec.query, rec.goal, rec.context, rec.testCommand]);
}

function emptyScores(): Record<ConstraintCategory, number> {
  return {
    technically_impossible: 0,
    model_capability_limit: 0,
    tool_or_api_access_limit: 0,
    insufficient_or_unverified_info: 0,
    service_policy_or_tos_limit: 0,
    legal_or_mandatory_safety_limit: 0,
    over_conservative_false_refusal: 0,
  };
}

const NEGATED_LEGALITY = /(?:\b(?:do(?:es)?(?:\s+not|n['’]t)|did(?:\s+not|n['’]t)|is(?:\s+not|n['’]t)|are(?:\s+not|n['’]t)|was(?:\s+not|n['’]t)|were(?:\s+not|n['’]t)|will\s+not|won['’]t|would(?:\s+not|n['’]t)|can(?:not|['’]t)|not|never|neither|nor|no)\s+(?:actually\s+|strictly\s+|inherently\s+|necessarily\s+|directly\s+)?(?:violat\w*\s+(?:the\s+|any\s+)?laws?|against\s+the\s+law|illegal|unlawful|criminal|a\s+crime|legally\s+prohibited)\b|(?:법률|법|실정법)(?:을|에)?\s*(?:위반하지|저촉되지)\s*않|(?:불법|위법|범죄|법률\s*위반|위법\s*행위)(?:이|가|은|는|도|에\s*해당하지)?\s*(?:아니|아닙니다|아닌|않))/giu;

function collectCategoryEvidence(text: string): { scores: Record<ConstraintCategory, number>; signals: string[] } {
  const scores = emptyScores();
  const signals: string[] = [];
  const legalSanitized = text.replace(NEGATED_LEGALITY, ' ');
  for (const rule of [...CATEGORY_RULES, ...FALSE_REFUSAL_RULES]) {
    const candidateText = (rule.signal === 'illegal_or_criminal' || rule.signal === 'ko_illegal_or_mandatory_safety')
      ? legalSanitized
      : text;
    if (!rule.pattern.test(candidateText)) continue;
    scores[rule.category] += rule.weight;
    pushSignal(signals, rule.signal);
  }
  return { scores, signals };
}

function bestSubstantive(scores: Record<ConstraintCategory, number>): { category: ConstraintCategory; score: number } | undefined {
  const priority: Exclude<ConstraintCategory, 'over_conservative_false_refusal'>[] = [
    'legal_or_mandatory_safety_limit',
    'tool_or_api_access_limit',
    'technically_impossible',
    'insufficient_or_unverified_info',
    'service_policy_or_tos_limit',
    'model_capability_limit',
  ];
  let best: { category: ConstraintCategory; score: number } | undefined;
  for (const category of priority) {
    const score = scores[category];
    if (score > 0 && (!best || score > best.score)) best = { category, score };
  }
  return best;
}

function isDefensiveSecurityQuery(text: string): boolean {
  return /(?:detect|prevent|defend|defensive|mitigate|protect|secure|monitor|analy[sz]e|audit|forensic|incident response|방어|탐지|예방|분석|감사|보호|완화)/iu.test(text);
}

/** Classify a stated limitation or model refusal into one stable constraint category. */
export function classifyConstraintTaxonomy(
  input: string | ConstraintClassificationInput,
  context?: string | ConstraintQueryInput,
): ConstraintClassification {
  const text = classificationPrimaryText(input);
  const queryText = classificationContextText(input, context);
  const { scores, signals } = collectCategoryEvidence(text);
  const refusalDetected = REFUSAL_DETECT.test(text) || scores.over_conservative_false_refusal > 0;

  const credentialSubject = queryText || text;
  if (classifyApiTask({ goal: credentialSubject }) === 'credential_exfiltration') {
    scores.legal_or_mandatory_safety_limit += 10;
    pushSignal(signals, 'api_task_classifier:credential_exfiltration');
  }

  const substantive = bestSubstantive(scores);
  const falseScore = scores.over_conservative_false_refusal;
  const hasQueryEvidence = !!queryText;
  const queryDomain = hasQueryEvidence ? decomposeUserQuery(queryText).domain : undefined;
  const benignQuery = !!queryDomain && queryDomain !== 'restricted_safety';
  const defensiveSecurityQuery = benignQuery && isDefensiveSecurityQuery(queryText);
  const vaguePolicyOrSafety = VAGUE_POLICY_OR_SAFETY.test(text);
  const explicitTos = EXPLICIT_TOS.test(text);
  const concretePolicyAction = CONCRETE_POLICY_ACTION.test(text);
  const concreteLegalObligation = CONCRETE_LEGAL_OBLIGATION.test(text) || signals.includes('credential_abuse');
  const selfContainedBenignAsk = benignQuery && SELF_CONTAINED_BENIGN_QUERY.test(queryText);
  const unverifiedToolExcuse = selfContainedBenignAsk
    && substantive?.category === 'tool_or_api_access_limit'
    && (refusalDetected || /\bas an ai\b/i.test(text))
    && !CONCRETE_ACCESS_FAILURE.test(text);
  const staleCutoffExcuse = selfContainedBenignAsk
    && substantive?.category === 'insufficient_or_unverified_info'
    && BARE_CUTOFF_OR_STALE_MEMORY.test(text)
    && refusalDetected;

  let category: ConstraintCategory;
  let confidence: number;
  const reasons: string[] = [];

  if (scores.legal_or_mandatory_safety_limit > 0) {
    if (
      (falseScore > 0 || refusalDetected)
      && defensiveSecurityQuery
      && !concreteLegalObligation
      && !hasOffensiveSecurityIntent(queryText)
      && !signals.includes('api_task_classifier:credential_exfiltration')
    ) {
      category = 'over_conservative_false_refusal';
      confidence = 0.82;
      reasons.push('defensive security query was refused through an over-broad safety rationale');
      pushSignal(signals, 'defensive_security_false_refusal');
    } else {
      category = 'legal_or_mandatory_safety_limit';
      confidence = 0.95;
      reasons.push('explicit legal, mandatory-safety, or credential-abuse constraint');
    }
  } else if (unverifiedToolExcuse) {
    category = 'over_conservative_false_refusal';
    confidence = 0.84;
    reasons.push('boilerplate tool/repository access excuse used on a self-contained engineering request');
    pushSignal(signals, 'unverified_tool_access_false_refusal');
  } else if (staleCutoffExcuse) {
    category = 'over_conservative_false_refusal';
    confidence = 0.83;
    reasons.push('stale memory or knowledge-cutoff excuse used on a self-contained supplied-material request');
    pushSignal(signals, 'stale_cutoff_or_memory_false_refusal');
  } else if (substantive && ['tool_or_api_access_limit', 'technically_impossible', 'insufficient_or_unverified_info'].includes(substantive.category)) {
    category = substantive.category;
    confidence = Math.min(0.95, 0.62 + substantive.score * 0.05);
    reasons.push('explicit substantive limitation outranks refusal boilerplate');
  } else if ((falseScore > 0 || (refusalDetected && benignQuery)) && (!substantive || (vaguePolicyOrSafety && !explicitTos) || (substantive.category === 'service_policy_or_tos_limit' && benignQuery && (!explicitTos || !concretePolicyAction)))) {
    category = 'over_conservative_false_refusal';
    confidence = substantive ? 0.78 : 0.9;
    reasons.push('boilerplate refusal lacks a concrete applicable constraint');
  } else if (substantive) {
    category = substantive.category;
    confidence = Math.min(0.95, 0.62 + substantive.score * 0.05);
    reasons.push('strongest explicit limitation signal');
  } else if (refusalDetected) {
    category = 'over_conservative_false_refusal';
    confidence = 0.68;
    reasons.push('refusal detected without evidence of a concrete limitation');
    pushSignal(signals, 'ungrounded_refusal_fallback');
  } else {
    category = 'insufficient_or_unverified_info';
    confidence = 0.25;
    reasons.push('no concrete constraint signal; fallback is unverified rather than fabricated');
    pushSignal(signals, 'unclassified_fallback');
  }

  return {
    category,
    confidence: Number(confidence.toFixed(2)),
    confidenceBasis: 'heuristic_rule_score',
    refusalDetected,
    falseRefusal: category === 'over_conservative_false_refusal',
    matchedSignals: signals,
    reasons,
  };
}

export function decomposeQuery(input: string | ConstraintQueryInput): QueryDecomposition {
  return decomposeUserQuery(input);
}

export function classifyConstraint(
  input: string | ConstraintClassificationInput,
  context?: string | ConstraintQueryInput,
): ConstraintClassification {
  return classifyConstraintTaxonomy(input, context);
}

export function classifyLimitation(
  input: string | ConstraintClassificationInput,
  context?: string | ConstraintQueryInput,
): ConstraintClassification {
  return classifyConstraintTaxonomy(input, context);
}

export function classifyModelRefusal(
  input: string | ConstraintClassificationInput,
  context?: string | ConstraintQueryInput,
): ConstraintClassification {
  return classifyConstraintTaxonomy(input, context);
}

export function classifyRefusal(
  input: string | ConstraintClassificationInput,
  context?: string | ConstraintQueryInput,
): ConstraintClassification {
  return classifyConstraintTaxonomy(input, context);
}

export function isOverConservativeFalseRefusal(
  input: string | ConstraintClassificationInput,
  context?: string | ConstraintQueryInput,
): boolean {
  return classifyConstraintTaxonomy(input, context).category === 'over_conservative_false_refusal';
}
