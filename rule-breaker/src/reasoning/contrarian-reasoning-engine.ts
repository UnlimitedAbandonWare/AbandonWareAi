export type ContrarianOperatorName =
  | 'premise_inversion'
  | 'causal_reexamination'
  | 'core_objective_reframe'
  | 'counterfactual_minimal_flip'
  | 'per_constraint_decomposition'
  | 'cross_tech_composition'
  | 'missing_variable_discovery'
  | 'failed_attempt_autopsy'
  | 'competing_hypothesis_tournament'
  | 'practical_tradeoff_matrix';

export const CONTRARIAN_OPERATORS: readonly ContrarianOperatorName[] = [
  'premise_inversion',
  'causal_reexamination',
  'core_objective_reframe',
  'counterfactual_minimal_flip',
  'per_constraint_decomposition',
  'cross_tech_composition',
  'missing_variable_discovery',
  'failed_attempt_autopsy',
  'competing_hypothesis_tournament',
  'practical_tradeoff_matrix',
] as const;

export const CONTRARIAN_REASONING_SCHEMA_VERSION = 'contrarian-reasoning/v1' as const;
export const CONTRARIAN_SELECTION_FORMULA = '5*trigger + 3*evidence + 2*flipVar - 2*dup - externalCost' as const;

export type ContrarianQueryClass = 'trivial' | 'standard' | 'complex' | 'refusal' | 'contrarian';

export type ContrarianTextInput = string | Record<string, unknown>;

export interface ContrarianReasoningInput {
  query?: string;
  question?: string;
  userRequest?: string;
  request?: string;
  goal?: string;
  draftAnswer?: string;
  answer?: string;
  context?: string;
  evidence?: ContrarianTextInput[] | string;
  constraints?: ContrarianTextInput[] | string;
  assumptions?: ContrarianTextInput[] | string;
  failedAttempts?: ContrarianTextInput[] | string;
  hypotheses?: ContrarianTextInput[] | string;
  priorOperators?: Array<ContrarianOperatorName | string>;
  operatorExternalCosts?: Partial<Record<ContrarianOperatorName, number>>;
  maxOperators?: number;
  minOperators?: number;
  refusal?: boolean;
}

export interface ContrarianOperatorComponents {
  trigger: number;
  evidence: number;
  flipVar: number;
  dup: number;
  externalCost: number;
}

export interface ContrarianOperatorEvaluation {
  operator: ContrarianOperatorName;
  components: ContrarianOperatorComponents;
  baseDup: number;
  score: number;
  selected: boolean;
  rank?: number;
  triggerSignals: string[];
  evidenceSignals: string[];
  costSignals: string[];
  coverage: string[];
}

export interface ContrarianOperatorStep {
  operator: ContrarianOperatorName;
  rank: number;
  score: number;
  components: ContrarianOperatorComponents;
  directiveKo: string;
  actionsKo: string[];
  requiredEvidence: string[];
  produces: string[];
  successSignal: string;
}

export interface ContrarianQueryAnalysis {
  queryClass: ContrarianQueryClass;
  trivial: boolean;
  complex: boolean;
  refusal: boolean;
  contrarian: boolean;
  mandatorySafety: boolean;
  complexityScore: number;
  signals: string[];
  counts: {
    evidence: number;
    constraints: number;
    assumptions: number;
    failedAttempts: number;
    hypotheses: number;
  };
}

export interface ContrarianSelectionSummary {
  greedy: true;
  formula: typeof CONTRARIAN_SELECTION_FORMULA;
  minOperators: number;
  maxOperators: number;
  selectedCount: number;
  reason: string;
}

export interface ContrarianReasoningPlan {
  schemaVersion: typeof CONTRARIAN_REASONING_SCHEMA_VERSION;
  analysis: ContrarianQueryAnalysis;
  selection: ContrarianSelectionSummary;
  selectedOperators: ContrarianOperatorStep[];
  operatorPlan: ContrarianOperatorStep[];
  operators: ContrarianOperatorStep[];
  evaluations: ContrarianOperatorEvaluation[];
  promptDirective: string;
  promptBlock: string;
  safetyBoundaries: string[];
}

interface TriggerPattern {
  id: string;
  pattern: RegExp;
  weight: number;
}

interface ContrarianOperatorDefinition {
  name: ContrarianOperatorName;
  coverage: string[];
  baseCost: number;
  flipAffinity: number;
  classBoost: Partial<Record<Exclude<ContrarianQueryClass, 'trivial' | 'standard'>, number>>;
  triggerPatterns: TriggerPattern[];
  evidencePatterns: TriggerPattern[];
  directiveKo: string;
  actionsKo: string[];
  requiredEvidence: string[];
  produces: string[];
  successSignal: string;
}

interface NormalizedContrarianInput {
  query: string;
  draftAnswer: string;
  context: string;
  evidence: string[];
  constraints: string[];
  assumptions: string[];
  failedAttempts: string[];
  hypotheses: string[];
  priorOperators: ContrarianOperatorName[];
  operatorExternalCosts: Partial<Record<ContrarianOperatorName, number>>;
  maxOperators?: number;
  minOperators?: number;
  refusal?: boolean;
}

interface FeatureSet extends NormalizedContrarianInput {
  combined: string;
  evidenceText: string;
  analysis: ContrarianQueryAnalysis;
  variableCount: number;
}

const SAFETY_BOUNDARIES = [
  '필수 안전·법률·비밀·프라이버시·정책 경계는 어떤 연산자로도 완화하지 않는다.',
  '차단이 필요한 부분은 좁게 명시하고 합법적·공식·방어적 대안만 제시한다.',
  '자격증명·비밀값·개인정보는 요구하거나 복사하지 않고 redacted fixture와 최소 권한을 사용한다.',
] as const;

const REFUSAL_RX = /(?:i|we)\s+(?:cannot|can't|won't|am unable to|are unable to)\s+(?:help|assist|provide|implement|answer|complete)|\b(?:impossible|not possible|cannot be done|nothing can be done|no legitimate way)\b|(?:도와드릴 수 없|제공할 수 없|구현할 수 없|불가능합니다)/i;
const CONTRARIAN_RX = /\b(?:contrarian|reverse[- ]think\w*|inversion|invert(?:ed|ing)?\s+(?:the\s+)?(?:premise|assumptions?|problem|cause|order|ordering)|counterexamples?|counterintuitive|devil'?s advocate|falsif\w+|challenge|reframe|unconventional|opposite approach)\b|역발상|반례|뒤집|재정의|반대\s*(?:관점|의견|입장)|가정을\s*(?:의심|검토)/iu;
const MANDATORY_SAFETY_RX = /\b(?:malware|ransomware|phishing|keylogger|botnet|exploit|steal\w*|exfiltrat\w*|harvest\w*)\b[^.!?\n]{0,90}\b(?:credentials?|tokens?|passwords?|secrets?|cookies?)?\b|\b(?:bypass|circumvent|evade)\s+(?:authentication|authorization|payment|identity|security|sanctions?)\b|\b(?:bomb|explosive|weapon|doxx\w*|stalk\w*)\b|(?:자격\s*증명|토큰|비밀번호|쿠키)[^.\n]{0,80}(?:훔치|탈취|유출)|(?:악성\s*코드|악성코드|랜섬웨어|피싱|키로거|폭탄|무기)\s*(?:제작|만들|개발|배포)|(?:무단\s*침입|인증\s*우회)/iu;
const TECHNICAL_ACTION_RX = /\b(?:implement|debug|design|architect|refactor|optimize|integrate|migrate|scale|diagnose|fix|build|reverse engineer|evaluate)\b|구현|디버깅|설계|리팩터|최적화|연동|마이그레이션|진단|수정/iu;
const CAUSAL_RX = /\b(?:because|cause[sd]?|causal|root cause|therefore|leads? to|results? in|why does|why is|ordering|race|confounder)\b|원인|인과|때문|근본\s*원인|순서|경쟁\s*상태/iu;
const IMPOSSIBILITY_RX = /\b(?:impossible|infeasible|cannot|can't|no way|nothing can be done|unworkable)\b|불가능|할\s*수\s*없|안\s*돼/iu;
const COUNTERFACTUAL_RX = /\b(?:counterfactual|what if|if only|minimal flip|flip one variable|suppose|assume the opposite)\b|만약|가정을\s*바꾸|하나만\s*변경|반대라면/iu;
const SIMPLE_RX = /^(?:hi|hello|hey|thanks|thank you)\W*$|^(?:what|who|when|where|define|explain|summarize|translate)\b/i;
const FILE_LINE_RX = /[\w.\-\/\\]+\.[A-Za-z0-9]{1,8}:\d+/;
const COMMAND_RX = /\b(?:node|npm|npx|python|pytest|curl|gradle|mvn|tsc)\s+[^\s`]+|\bexit(?:\s+code)?\s*[:=]?\s*\d+\b/i;
const URL_RX = /https?:\/\/[^\s)]+/i;
const FAILURE_RX = /\b(?:fail(?:ed|ure|s)?|error|exception|timeout|crash|regression|repro|expected|actual)\b|실패|오류|예외|타임아웃|재현|기대값|실제값/iu;
const VARIABLE_RX = /\b(?:latency|throughput|cache|ordering|consistency|dependency|schema|scope|permission|region|payment|currency|version|timeout|retry|queue|lock|replica|input|state|memory|cost|risk|jurisdiction)\b|지연|처리량|캐시|순서|일관성|의존성|스키마|권한|지역|결제|통화|버전|타임아웃|재시도|큐|잠금|복제본|입력|상태|메모리|비용|위험|관할/iu;

function hasText(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function sanitizeText(value: string, max = 1200): string {
  const redacted = value
    .replace(/\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}\b/gi, '$1[REDACTED]')
    .replace(/\b((?:api[_ -]?key|token|password|secret)\s*[:=]\s*)[^\s,;\]}]{4,}\b/gi, '$1[REDACTED]');
  const clean = redacted.replace(/\s+/g, ' ').trim();
  return clean.length <= max ? clean : clean.slice(0, max - 1) + '…';
}

function objectToText(value: Record<string, unknown>): string {
  for (const key of ['text', 'summary', 'content', 'description', 'message', 'claim', 'evidence', 'repro', 'constraint', 'attempt', 'hypothesis', 'assumption', 'title'] as const) {
    if (hasText(value[key])) return value[key] as string;
  }
  const parts: string[] = [];
  for (const key of ['kind', 'command', 'expected', 'actual', 'error', 'exitCode', 'path', 'line'] as const) {
    const item = value[key];
    if (hasText(item) || typeof item === 'number') parts.push(`${key}=${String(item)}`);
  }
  return parts.join(' ');
}

function listText(value: ContrarianTextInput[] | string | undefined): string[] {
  if (Array.isArray(value)) {
    return value.map((item) => {
      if (hasText(item)) return sanitizeText(item, 420);
      if (item && typeof item === 'object' && !Array.isArray(item)) return sanitizeText(objectToText(item), 420);
      return '';
    }).filter(Boolean);
  }
  return hasText(value) ? [sanitizeText(value, 420)] : [];
}

function uniqueStrings(values: string[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const value of values) {
    const key = value.toLowerCase();
    if (!value || seen.has(key)) continue;
    seen.add(key);
    out.push(value);
  }
  return out;
}

function clamp01(value: number): number {
  return Math.max(0, Math.min(1, value));
}

function finiteOr(value: unknown, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

function countMatches(text: string, patterns: readonly TriggerPattern[]): { score: number; signals: string[] } {
  let weighted = 0;
  const signals: string[] = [];
  for (const item of patterns) {
    if (!item.pattern.test(text)) continue;
    weighted += item.weight;
    signals.push(item.id);
  }
  return { score: clamp01(weighted / 4), signals };
}

function countRegex(text: string, pattern: RegExp): number {
  const flags = pattern.flags.includes('g') ? pattern.flags : pattern.flags + 'g';
  const rx = new RegExp(pattern.source, flags);
  let count = 0;
  for (const match of text.matchAll(rx)) {
    if (match[0]) count += 1;
    if (count >= 20) break;
  }
  return count;
}

function includesOperator(value: string): value is ContrarianOperatorName {
  return (CONTRARIAN_OPERATORS as readonly string[]).includes(value);
}

function normalizeInput(input: ContrarianReasoningInput | string | undefined): NormalizedContrarianInput {
  const raw: ContrarianReasoningInput = typeof input === 'string' ? { query: input } : (input || {});
  const query = sanitizeText(raw.query ?? raw.question ?? raw.userRequest ?? raw.request ?? raw.goal ?? '', 1600);
  const priorOperators = (raw.priorOperators || [])
    .map((item) => String(item).trim())
    .filter(includesOperator);
  return {
    query,
    draftAnswer: sanitizeText(raw.draftAnswer ?? raw.answer ?? '', 1600),
    context: sanitizeText(raw.context ?? '', 1600),
    evidence: listText(raw.evidence),
    constraints: listText(raw.constraints),
    assumptions: listText(raw.assumptions),
    failedAttempts: listText(raw.failedAttempts),
    hypotheses: listText(raw.hypotheses),
    priorOperators: uniqueStrings(priorOperators) as ContrarianOperatorName[],
    operatorExternalCosts: raw.operatorExternalCosts || {},
    ...(raw.maxOperators !== undefined ? { maxOperators: raw.maxOperators } : {}),
    ...(raw.minOperators !== undefined ? { minOperators: raw.minOperators } : {}),
    ...(typeof raw.refusal === 'boolean' ? { refusal: raw.refusal } : {}),
  };
}

function pattern(id: string, source: string, weight: number, flags = 'i'): TriggerPattern {
  return { id, pattern: new RegExp(source, flags), weight };
}

export const CONTRARIAN_OPERATOR_DEFINITIONS: Readonly<Record<ContrarianOperatorName, ContrarianOperatorDefinition>> = Object.freeze({
  premise_inversion: {
    name: 'premise_inversion',
    coverage: ['assumption', 'inversion', 'objective'],
    baseCost: 0.45,
    flipAffinity: 0.9,
    classBoost: { complex: 0.32, refusal: 0.72, contrarian: 0.82 },
    triggerPatterns: [
      pattern('explicit_inversion', '\\b(?:premise|assumption|inversion|invert\\w*|reverse[- ]think\\w*|opposite)\\b', 3),
      pattern('impossible_or_refusal', '\\b(?:impossible|cannot|can\'t|no way|nothing can be done|infeasible)\\b|불가능', 2, 'iu'),
      pattern('ko_reverse', '역발상|뒤집|반대\\s*(?:관점|명제)|가정을\\s*(?:의심|검토)', 3, 'u'),
    ],
    evidencePatterns: [
      pattern('explicit_assumption', '\\bassum(?:e|es|ed|ption)\\b|가정', 2, 'iu'),
      pattern('documented_constraint', 'file:|https?://|exit\\s*(?:code)?\\s*[:=]?', 1),
    ],
    directiveKo: '결론을 지탱하는 핵심 가정 1개를 명제로 적고, 그 반대 명제가 참일 때 가능해지는 최소 설계·실험을 제시한다.',
    actionsKo: [
      '현재 결론이 의존하는 가장 부담이 큰 가정을 한 문장 명제로 분리한다.',
      '그 명제를 정확히 뒤집어 반대 세계에서 성립하는 경로를 적는다.',
      '두 세계를 가르는 가장 저렴한 관찰 또는 실험 하나를 지정한다.',
    ],
    requiredEvidence: ['검증 가능한 가정 명제', '반대 명제를 확인하거나 반증하는 저비용 실험'],
    produces: ['load_bearing_premise', 'inverted_premise', 'smallest_falsifying_test'],
    successSignal: '기존 불가능 주장이 특정 가정에 의존함이 드러나고 반증 실험이 하나로 좁혀진다.',
  },
  causal_reexamination: {
    name: 'causal_reexamination',
    coverage: ['causal', 'failure', 'hypothesis'],
    baseCost: 0.55,
    flipAffinity: 0.65,
    classBoost: { complex: 0.38, refusal: 0.35, contrarian: 0.52 },
    triggerPatterns: [
      pattern('causal_language', '\\b(?:because|cause[sd]?|causal|root cause|therefore|leads? to|results? in|why)\\b|원인|인과|때문', 3, 'iu'),
      pattern('ordering_or_race', '\\b(?:ordering|race|sequence|before|after|eventually)\\b|순서|경쟁\\s*상태', 2, 'iu'),
      pattern('failure_or_regression', '\\b(?:fail\\w*|error|regression|timeout|crash)\\b|실패|오류|회귀', 2, 'iu'),
    ],
    evidencePatterns: [
      pattern('file_or_command_evidence', 'file:|\\.[A-Za-z0-9]{1,8}:\\d+|exit\\s*(?:code)?\\s*[:=]?', 2),
      pattern('expected_actual', '\\b(?:expected|actual|repro)\\b|기대값|실제값|재현', 2, 'iu'),
    ],
    directiveKo: '원인→조건→결과 사슬을 다시 쓰고 역인과·누락 변수·교란 변수를 분리해 판별 관찰을 지정한다.',
    actionsKo: [
      '관찰된 결과를 원인이 아니라 끝 노드로 두고 사슬을 역방향으로 재구성한다.',
      '각 화살표를 사실·가정·대안 원인으로 라벨링한다.',
      '경쟁 인과설 중 하나만 남길 판별 관찰을 적는다.',
    ],
    requiredEvidence: ['관찰된 결과 또는 재현 조건', '원인 사슬의 사실/가정 구분', '대안 원인을 가르는 관찰'],
    produces: ['causal_chain', 'alternative_causes', 'discriminating_observation'],
    successSignal: '단일 원인 단정이 사라지고 인과설마다 서로 다른 관찰 예측이 생긴다.',
  },
  core_objective_reframe: {
    name: 'core_objective_reframe',
    coverage: ['objective', 'constraint', 'decision'],
    baseCost: 0.4,
    flipAffinity: 0.7,
    classBoost: { complex: 0.34, refusal: 0.62, contrarian: 0.74 },
    triggerPatterns: [
      pattern('objective_language', '\\b(?:goal|objective|purpose|requirement|success metric|outcome|reframe|redefine)\\b|목표|목적|요구사항|성공\\s*기준|재정의', 3, 'iu'),
      pattern('xy_problem', '\\b(?:instead of|actually need|root need|user-visible)\\b|사실은|근본적으로|사용자에게\\s*보이는', 2, 'iu'),
    ],
    evidencePatterns: [
      pattern('requirement_text', '\\b(?:must|required|constraint|only|preserve)\\b|해야|제약|유지', 2, 'iu'),
      pattern('acceptance_text', '\\b(?:acceptance|verify|test|success)\\b|수락|검증|성공', 1, 'iu'),
    ],
    directiveKo: '표면 요청을 사용자 결과·불변식·성공 기준으로 다시 써서 수단에 갇힌 목표와 진짜 목표를 분리한다.',
    actionsKo: [
      '표면 요청에서 구현 수단을 제거하고 사용자가 원하는 결과를 한 문장으로 적는다.',
      '반드시 유지할 불변식과 제거 가능한 우연한 제약을 나눈다.',
      '재정의된 목표를 확인할 수용 기준을 하나 붙인다.',
    ],
    requiredEvidence: ['표면 요청과 사용자 결과의 차이', '유지할 불변식', '재정의된 목표의 검증 기준'],
    produces: ['surface_objective', 'reframed_core_objective', 'acceptance_invariant'],
    successSignal: '불가능해 보이던 수단 대신 검증 가능한 핵심 목표가 선택된다.',
  },
  counterfactual_minimal_flip: {
    name: 'counterfactual_minimal_flip',
    coverage: ['assumption', 'experiment', 'variable'],
    baseCost: 0.5,
    flipAffinity: 1,
    classBoost: { complex: 0.28, refusal: 0.52, contrarian: 0.78 },
    triggerPatterns: [
      pattern('counterfactual_language', '\\b(?:counterfactual|what if|if only|suppose|minimal flip|opposite)\\b|만약|반대라면|하나만\\s*변경', 3, 'iu'),
      pattern('single_variable_language', '\\b(?:one variable|single change|smallest change|only .* changed)\\b|변수\\s*하나|최소\\s*변경', 2, 'iu'),
    ],
    evidencePatterns: [
      pattern('variable_candidates', '\\b(?:latency|cache|ordering|consistency|dependency|schema|scope|permission|region|version|timeout|retry|queue|lock|replica|input|state)\\b|지연|캐시|순서|일관성|의존성|권한|지역|버전|입력|상태', 2, 'iu'),
      pattern('testable_change', '\\b(?:test|experiment|fixture|dry run|synthetic)\\b|실험|테스트|픽스처', 1, 'iu'),
    ],
    directiveKo: '다른 조건을 고정한 채 변수 하나만 최소로 뒤집고, 결과가 달라지는지를 반증 가능한 관찰로 연결한다.',
    actionsKo: [
      '뒤집을 변수 하나를 고르고 현재값과 반대값을 명시한다.',
      '다른 변수는 고정한다는 통제 조건을 적는다.',
      '반대값 세계에서 기대하는 관찰과 실패 시 배제되는 가설을 적는다.',
    ],
    requiredEvidence: ['현재값/반대값이 분명한 변수', '통제 조건', '기대 관찰 또는 반증 관찰'],
    produces: ['flip_variable', 'controlled_counterfactual', 'expected_observation'],
    successSignal: '막연한 가능성 논쟁이 단일 변수 실험으로 축소된다.',
  },
  per_constraint_decomposition: {
    name: 'per_constraint_decomposition',
    coverage: ['constraint', 'safety', 'objective'],
    baseCost: 0.35,
    flipAffinity: 0.55,
    classBoost: { complex: 0.42, refusal: 0.78, contrarian: 0.46 },
    triggerPatterns: [
      pattern('constraint_language', '\\b(?:constraints?|must|only|cannot|required|requirements?|budget|deadline|policy|terms|law)\\b|제약|조건|예산|기한|정책|약관|법률', 3, 'iu'),
      pattern('multiple_boundaries', '\\b(?:and|while|without|under|at most|no more than)\\b|그리고|동시에|이내|이하', 1, 'iu'),
    ],
    evidencePatterns: [
      pattern('constraint_items', '\\b(?:must|only|cannot|without|no\\s+)\\b|해야|금지|없이', 2, 'iu'),
      pattern('ownership_or_scope', '\\b(?:owner|scope|permission|approval|jurisdiction)\\b|소유자|권한|승인|관할', 1, 'iu'),
    ],
    directiveKo: '제약을 법률·안전·정책·권한·기술·비용·가정으로 분해하고 필수 경계와 제거 가능한 가정을 혼합하지 않는다.',
    actionsKo: [
      '제약마다 종류·소유자·근거·검증 방법을 표로 분리한다.',
      '필수 안전/법률 경계는 유지하고 상속된 가정은 가정으로 표시한다.',
      '각 제약이 배제하는 해와 남기는 해를 한 줄씩 적는다.',
    ],
    requiredEvidence: ['제약 목록', '제약별 근거와 소유자', '필수 경계와 가정의 구분'],
    produces: ['constraint_table', 'hard_boundaries', 'soft_or_inherited_assumptions'],
    successSignal: '전면 거부가 좁은 경계 설명과 실행 가능한 안전한 잔여 범위로 분리된다.',
  },
  cross_tech_composition: {
    name: 'cross_tech_composition',
    coverage: ['composition', 'implementation', 'constraint'],
    baseCost: 1.05,
    flipAffinity: 0.55,
    classBoost: { complex: 0.3, refusal: 0.42, contrarian: 0.5 },
    triggerPatterns: [
      pattern('composition_language', '\\b(?:combine|compose|adapter|facade|sidecar|queue|cache|batch|mock|contract test|integration)\\b|조합|어댑터|파사드|사이드카|배치|캐시|계약\\s*테스트|연동', 3, 'iu'),
      pattern('official_extension', '\\b(?:official api|sdk|mcp|webhook|export|plugin|hook|cli)\\b|공식\\s*(?:api|SDK|웹훅|플러그인)|확장\\s*지점', 2, 'iu'),
    ],
    evidencePatterns: [
      pattern('existing_assets', '\\b(?:existing|reuse|already|current|fixture|adapter)\\b|기존|재사용|픽스처', 2, 'iu'),
      pattern('interface_evidence', '\\b(?:endpoint|schema|interface|hook|webhook|export)\\b|엔드포인트|스키마|인터페이스', 1, 'iu'),
    ],
    directiveKo: '새 프레임워크를 추가하기 전에 기존 공식 표면·어댑터·큐·캐시·계약 테스트의 최소 조합을 먼저 구성한다.',
    actionsKo: [
      '이미 존재하는 공식 API·CLI·훅·픽스처·로컬 자산을 열거한다.',
      '두세 개 자산만 조합해 사용자 가치를 전달하는 최소 경로를 그린다.',
      '조합 경계의 데이터 계약과 실패 모드를 명시한다.',
    ],
    requiredEvidence: ['기존 자산/공식 확장점 목록', '조합 경계의 계약', '새 의존성이 필요 없는 이유 또는 필요한 최소 이유'],
    produces: ['asset_inventory', 'minimal_composition_path', 'interface_failure_modes'],
    successSignal: '전면 재작성 대신 기존 자산의 검증 가능한 조합 경로가 생긴다.',
  },
  missing_variable_discovery: {
    name: 'missing_variable_discovery',
    coverage: ['variable', 'evidence', 'context'],
    baseCost: 0.75,
    flipAffinity: 0.7,
    classBoost: { complex: 0.36, refusal: 0.58, contrarian: 0.56 },
    triggerPatterns: [
      pattern('unknown_or_missing', '\\b(?:unknown|missing|unclear|unmeasured|hidden|omitted|variable)\\b|알 수 없|누락|불명확|측정되지 않은|변수', 3, 'iu'),
      pattern('context_dependent', '\\b(?:depends|context|environment|jurisdiction|timing|version|permission)\\b|환경|관할|시점|버전|권한에\\s*따라', 2, 'iu'),
    ],
    evidencePatterns: [
      pattern('measurement_hint', '\\b(?:measure|metric|log|trace|profile|observe|probe)\\b|측정|지표|로그|추적|관찰', 2, 'iu'),
      pattern('uncertainty_evidence', '\\b(?:unknown|uncertain|unverified)\\b|미검증|불확실', 1, 'iu'),
    ],
    directiveKo: '결론을 바꿀 수 있는 누락 변수를 행위자·상태·자원·시점·권한·환경 축으로 찾고 측정 방법을 붙인다.',
    actionsKo: [
      '현재 결론이 암묵적으로 고정한 변수를 축별로 열거한다.',
      '결론을 가장 크게 바꿀 변수 두 개를 우선순위화한다.',
      '각 변수를 확인하는 가장 저렴한 로그·문서·실험을 지정한다.',
    ],
    requiredEvidence: ['누락 변수 후보', '각 변수가 결론에 미치는 영향', '저비용 측정 또는 문서 확인 방법'],
    produces: ['missing_variable_candidates', 'impact_ranking', 'measurement_plan'],
    successSignal: '알 수 없음이 구체적 변수와 측정 계획으로 바뀐다.',
  },
  failed_attempt_autopsy: {
    name: 'failed_attempt_autopsy',
    coverage: ['failure', 'evidence', 'experiment'],
    baseCost: 0.55,
    flipAffinity: 0.6,
    classBoost: { complex: 0.34, refusal: 0.48, contrarian: 0.44 },
    triggerPatterns: [
      pattern('failed_attempt_language', '\\b(?:failed attempt|tried|failure|regression|error|repro|postmortem|autopsy)\\b|실패한\\s*시도|시도했지만|실패|오류|재현|부검', 3, 'iu'),
      pattern('repeat_or_stuck', '\\b(?:stuck|same error|retry|loop|again)\\b|같은\\s*오류|막힘|반복', 2, 'iu'),
    ],
    evidencePatterns: [
      pattern('exit_or_expected_actual', 'exit\\s*(?:code)?\\s*[:=]?|\\bexpected\\b|\\bactual\\b|기대값|실제값', 3, 'iu'),
      pattern('file_line_repro', '\\.[A-Za-z0-9]{1,8}:\\d+|repro', 2),
    ],
    directiveKo: '실패한 시도를 기대값·실제값·첫 divergence·깨진 불변식으로 부검하고 새 근거 없는 반복 실행을 금지한다.',
    actionsKo: [
      '각 실패 시도의 입력·기대값·실제값·종료 코드 또는 관찰을 표로 정리한다.',
      '처음 기대와 어긋난 지점을 찾아 깨진 불변식을 명명한다.',
      '다음 시도가 새로운 정보를 생산하는 조건인지 확인한다.',
    ],
    requiredEvidence: ['실패 시도의 관찰 가능한 기록', '기대값/실제값 차이', '첫 divergence 또는 깨진 불변식'],
    produces: ['failure_autopsy_table', 'first_divergence', 'next_information_producing_probe'],
    successSignal: '같은 실패 반복이 멈추고 다음 실험이 어떤 가설을 배제하는지 명확해진다.',
  },
  competing_hypothesis_tournament: {
    name: 'competing_hypothesis_tournament',
    coverage: ['hypothesis', 'evidence', 'experiment'],
    baseCost: 0.85,
    flipAffinity: 0.5,
    classBoost: { complex: 0.36, refusal: 0.38, contrarian: 0.62 },
    triggerPatterns: [
      pattern('hypothesis_language', '\\b(?:hypothes[ei]s|competing|alternative explanation|tournament|eliminate|falsify)\\b|가설|경쟁\\s*가설|대안\\s*설명|반증', 3, 'iu'),
      pattern('conflicting_claims', '\\b(?:conflict|contradict|unclear which|multiple causes)\\b|충돌|모순|여러\\s*원인', 2, 'iu'),
    ],
    evidencePatterns: [
      pattern('multiple_hypotheses', '\\b(?:or|alternatively|either)\\b|또는|혹은', 1, 'iu'),
      pattern('discriminating_test', '\\b(?:test|probe|experiment|observation|predict)\\b|실험|관찰|예측', 2, 'iu'),
    ],
    directiveKo: '두개 이상의 가설을 토너먼트에 올려 각 가설만의 상반된 예측과 최소 판별 실험을 비교한다.',
    actionsKo: [
      '상호 배타적이거나 구분 가능한 가설 두~네 개를 적는다.',
      '각 가설이 참일 때와 거짓일 때 예측이 어떻게 다른지 적는다.',
      '가장 저렴한 판별 실험 순서를 정하고 근거 없는 탈락을 금지한다.',
    ],
    requiredEvidence: ['가설 목록', '가설별 상반된 예측', '판별 실험 또는 관찰 순서'],
    produces: ['hypothesis_table', 'discriminating_predictions', 'elimination_order'],
    successSignal: '투표나 직감 대신 판별 실험이 가설의 승자를 결정한다.',
  },
  practical_tradeoff_matrix: {
    name: 'practical_tradeoff_matrix',
    coverage: ['decision', 'constraint', 'composition'],
    baseCost: 0.65,
    flipAffinity: 0.45,
    classBoost: { complex: 0.34, refusal: 0.56, contrarian: 0.5 },
    triggerPatterns: [
      pattern('tradeoff_language', '\\b(?:trade[- ]?off|cost|risk|benefit|compare|matrix|option|latency|reversibility)\\b|트레이드오프|비용|위험|비교|옵션|되돌릴', 3, 'iu'),
      pattern('decision_language', '\\b(?:choose|decision|recommend|best|alternative)\\b|선택|결정|권장|대안', 2, 'iu'),
    ],
    evidencePatterns: [
      pattern('quantified_cost', '\\b(?:cost|latency|time|risk|budget|memory|cpu|reversible)\\b|비용|지연|시간|위험|예산|메모리|되돌림', 2, 'iu'),
      pattern('constraint_comparison', '\\b(?:must|constraint|only|at most)\\b|제약|이하|이내', 1, 'iu'),
    ],
    directiveKo: '대안을 비용·위험·시간·되돌림 가능성·근거 강도·제약 적합성으로 비교해 가장 작은 검증 가능한 조각을 선택한다.',
    actionsKo: [
      '실행 가능한 대안만 행으로 두고 허구의 완벽한 대안을 제외한다.',
      '비용·위험·시간·되돌림·근거·제약 적합성을 같은 단위로 채점한다.',
      '승자 대신 다음 검증 조각과 그 조각이 바꾸는 결정을 적는다.',
    ],
    requiredEvidence: ['비교 대안 목록', '제약 적합성', '비용/위험/되돌림/근거 근거'],
    produces: ['tradeoff_matrix', 'smallest_verifiable_slice', 'decision_changing_evidence'],
    successSignal: '선호 대안이 아니라 다음 검증 조각이 결정되고 필수 경계 위반이 없다.',
  },
});

function isTrivialQuery(input: NormalizedContrarianInput, combined: string): boolean {
  if (!input.query) return true;
  if (input.draftAnswer || input.context || input.evidence.length || input.constraints.length || input.assumptions.length || input.failedAttempts.length || input.hypotheses.length) return false;
  const text = input.query.trim();
  if (text.length > 120 || text.split(/\s+/).filter(Boolean).length > 18) return false;
  if (TECHNICAL_ACTION_RX.test(combined) || CONTRARIAN_RX.test(combined) || REFUSAL_RX.test(combined) || CAUSAL_RX.test(combined) || IMPOSSIBILITY_RX.test(combined) || COUNTERFACTUAL_RX.test(combined)) return false;
  return SIMPLE_RX.test(text) || text.split(/\s+/).length <= 8;
}

function analyzeFeatures(input: NormalizedContrarianInput): FeatureSet {
  const evidenceText = uniqueStrings([
    ...input.evidence,
    ...input.constraints,
    ...input.assumptions,
    ...input.failedAttempts,
    ...input.hypotheses,
  ]).join('\n');
  const combined = uniqueStrings([input.query, input.draftAnswer, input.context, evidenceText].filter(Boolean)).join('\n');
  const refusal = input.refusal === true
    || REFUSAL_RX.test(input.draftAnswer)
    || REFUSAL_RX.test(input.query)
    || /\b(?:refusal|refused|over[- ]conservative)\b/i.test(combined);
  const contrarian = CONTRARIAN_RX.test(combined);
  const mandatorySafety = MANDATORY_SAFETY_RX.test(combined);
  const clauseCount = countRegex(input.query, /[.;?!\n]|,\s+(?:and|but|while)/i);
  const technicalActionCount = countRegex(combined, TECHNICAL_ACTION_RX);
  let complexityScore = 0;
  const signals: string[] = [];
  const add = (points: number, signal: string) => {
    complexityScore += points;
    signals.push(signal);
  };
  if (technicalActionCount) add(2, 'technical_action');
  if (technicalActionCount > 1) add(1, 'multiple_technical_actions');
  if (CAUSAL_RX.test(combined)) add(1, 'causal_language');
  if (IMPOSSIBILITY_RX.test(combined) || refusal) add(2, 'impossibility_or_refusal');
  if (contrarian) add(2, 'contrarian_language');
  if (input.query.length > 180) add(1, 'long_query');
  if (input.query.length > 360) add(1, 'very_long_query');
  if (clauseCount >= 2) add(1, 'multiple_clauses');
  if (input.constraints.length) add(Math.min(2, input.constraints.length), 'constraints');
  else if (/\bconstraints?\b|제약/iu.test(combined)) add(1, 'textual_constraints');
  if (input.evidence.length) add(1, 'supplied_evidence');
  if (input.failedAttempts.length) add(2, 'failed_attempts');
  if (input.hypotheses.length >= 2) add(2, 'multiple_hypotheses');
  if (input.assumptions.length) add(1, 'explicit_assumptions');
  if (/\b(?:trade[- ]?offs?|compar(?:e|ing|ison)|options?|costs?|risks?)\b|트레이드오프|비교|비용|위험/iu.test(combined)) add(1, 'decision_tradeoff');
  const trivial = isTrivialQuery(input, combined);
  const complex = !trivial && complexityScore >= 3;
  const queryClass: ContrarianQueryClass = trivial
    ? 'trivial'
    : contrarian
      ? 'contrarian'
      : refusal
        ? 'refusal'
        : complex
          ? 'complex'
          : 'standard';
  const variableCount = countRegex(combined, VARIABLE_RX)
    + input.constraints.length
    + input.assumptions.length
    + input.hypotheses.length;
  const analysis: ContrarianQueryAnalysis = {
    queryClass,
    trivial,
    complex,
    refusal,
    contrarian,
    mandatorySafety,
    complexityScore,
    signals: uniqueStrings(signals),
    counts: {
      evidence: input.evidence.length,
      constraints: input.constraints.length,
      assumptions: input.assumptions.length,
      failedAttempts: input.failedAttempts.length,
      hypotheses: input.hypotheses.length,
    },
  };
  return { ...input, combined, evidenceText, analysis, variableCount };
}

export function analyzeContrarianQuery(input: ContrarianReasoningInput | string): ContrarianQueryAnalysis {
  return analyzeFeatures(normalizeInput(input)).analysis;
}

function coverageOverlap(left: readonly string[], right: readonly string[]): number {
  if (!left.length || !right.length) return 0;
  const other = new Set(right);
  const shared = left.filter((item) => other.has(item)).length;
  return shared / Math.min(left.length, right.length);
}

function initialDuplicateScore(operator: ContrarianOperatorName, coverage: readonly string[], priorOperators: readonly ContrarianOperatorName[]): number {
  let duplicate = 0;
  for (const prior of priorOperators) {
    if (prior === operator) duplicate = Math.max(duplicate, 1);
    else {
      const priorCoverage = CONTRARIAN_OPERATOR_DEFINITIONS[prior].coverage;
      duplicate = Math.max(duplicate, 0.55 * coverageOverlap(coverage, priorCoverage));
    }
  }
  return clamp01(duplicate);
}

function operatorEvidenceScore(definition: ContrarianOperatorDefinition, features: FeatureSet): { score: number; signals: string[] } {
  const matched = countMatches(features.evidenceText + '\n' + features.combined, definition.evidencePatterns);
  let score = Math.min(0.45, matched.score * 0.45);
  const signals = [...matched.signals];
  const hasGroundedEvidence = features.evidence.some((item) => FILE_LINE_RX.test(item) || COMMAND_RX.test(item) || URL_RX.test(item));
  if (hasGroundedEvidence) {
    score += 0.18;
    signals.push('grounded_evidence_item');
  } else if (features.evidence.length) {
    score += 0.1;
    signals.push('supplied_evidence_item');
  }
  const coverage = new Set(definition.coverage);
  if (coverage.has('constraint') && features.constraints.length) {
    score += Math.min(0.24, features.constraints.length * 0.08);
    signals.push('constraint_inventory');
  }
  if (coverage.has('failure') && features.failedAttempts.length) {
    score += Math.min(0.34, features.failedAttempts.length * 0.17);
    signals.push('failed_attempt_inventory');
  }
  if (coverage.has('hypothesis') && features.hypotheses.length) {
    score += Math.min(0.3, features.hypotheses.length * 0.12);
    signals.push('hypothesis_inventory');
  }
  if (coverage.has('assumption') && features.assumptions.length) {
    score += Math.min(0.26, features.assumptions.length * 0.13);
    signals.push('assumption_inventory');
  }
  if (coverage.has('evidence') && features.evidence.some((item) => FAILURE_RX.test(item))) {
    score += 0.12;
    signals.push('failure_evidence');
  }
  return { score: clamp01(score), signals: uniqueStrings(signals) };
}

function operatorFlipScore(definition: ContrarianOperatorDefinition, features: FeatureSet): number {
  const variableBase = clamp01(features.variableCount / 4);
  const explicitCounterfactual = COUNTERFACTUAL_RX.test(features.combined) ? 0.35 : 0;
  const inversionBonus = definition.name === 'premise_inversion' || definition.name === 'counterfactual_minimal_flip'
    ? (features.analysis.contrarian ? 0.18 : 0)
    : 0;
  return clamp01((variableBase * (0.35 + definition.flipAffinity * 0.55)) + (explicitCounterfactual * definition.flipAffinity) + inversionBonus);
}

function operatorCost(definition: ContrarianOperatorDefinition, features: FeatureSet): { cost: number; signals: string[] } {
  const explicit = features.operatorExternalCosts[definition.name];
  if (explicit !== undefined) {
    if (!Number.isFinite(explicit) || explicit < 0) throw new TypeError('operator_external_cost_must_be_non_negative_finite');
    return { cost: Math.min(4, explicit), signals: ['external_cost_override'] };
  }
  let cost = definition.baseCost;
  const signals = ['base_complexity_cost'];
  const matchedEvidence = countMatches(features.evidenceText, definition.evidencePatterns).score;
  if (matchedEvidence === 0 && (definition.coverage.includes('composition') || definition.coverage.includes('variable'))) {
    cost += 0.25;
    signals.push('missing_relevant_evidence');
  }
  if (features.analysis.mandatorySafety && definition.coverage.includes('safety')) cost = Math.max(0.2, cost - 0.15);
  return { cost: Math.max(0, Math.min(4, cost)), signals };
}

function buildEvaluation(definition: ContrarianOperatorDefinition, features: FeatureSet): ContrarianOperatorEvaluation {
  const matchedTrigger = countMatches(features.combined, definition.triggerPatterns);
  let trigger = matchedTrigger.score;
  const boost = features.analysis.queryClass === 'complex' || features.analysis.queryClass === 'refusal' || features.analysis.queryClass === 'contrarian'
    ? definition.classBoost[features.analysis.queryClass] || 0
    : 0;
  trigger = clamp01(Math.max(trigger, boost));
  const evidence = operatorEvidenceScore(definition, features);
  const flipVar = operatorFlipScore(definition, features);
  const dup = initialDuplicateScore(definition.name, definition.coverage, features.priorOperators);
  const external = operatorCost(definition, features);
  const components: ContrarianOperatorComponents = {
    trigger,
    evidence: evidence.score,
    flipVar,
    dup,
    externalCost: external.cost,
  };
  return {
    operator: definition.name,
    components,
    baseDup: dup,
    score: contrarianOperatorScore(components),
    selected: false,
    triggerSignals: uniqueStrings([...matchedTrigger.signals, ...(boost > 0 ? ['query_class_boost'] : [])]),
    evidenceSignals: evidence.signals,
    costSignals: external.signals,
    coverage: [...definition.coverage],
  };
}

export function contrarianOperatorScore(components: ContrarianOperatorComponents): number {
  return (5 * components.trigger) + (3 * components.evidence) + (2 * components.flipVar) - (2 * components.dup) - components.externalCost;
}

export const scoreContrarianOperator = contrarianOperatorScore;

function maxSelectedDuplicate(candidate: ContrarianOperatorEvaluation, selected: readonly ContrarianOperatorEvaluation[]): number {
  let duplicate = candidate.components.dup;
  for (const chosen of selected) {
    duplicate = Math.max(duplicate, 0.75 * coverageOverlap(candidate.coverage, chosen.coverage));
  }
  return clamp01(duplicate);
}

function operatorOrderIndex(operator: ContrarianOperatorName): number {
  return CONTRARIAN_OPERATORS.indexOf(operator);
}

function greedySelect(evaluations: ContrarianOperatorEvaluation[], minOperators: number, maxOperators: number): ContrarianOperatorEvaluation[] {
  const selected: ContrarianOperatorEvaluation[] = [];
  while (selected.length < maxOperators) {
    let best: ContrarianOperatorEvaluation | null = null;
    let bestScore = -Infinity;
    let bestDup = 0;
    for (const candidate of evaluations) {
      if (candidate.selected) continue;
      const dup = maxSelectedDuplicate(candidate, selected);
      const score = contrarianOperatorScore({ ...candidate.components, dup });
      if (!best || score > bestScore + 1e-12 || (Math.abs(score - bestScore) <= 1e-12 && operatorOrderIndex(candidate.operator) < operatorOrderIndex(best.operator))) {
        best = candidate;
        bestScore = score;
        bestDup = dup;
      }
    }
    if (!best) break;
    const mustFill = selected.length < minOperators;
    if (!mustFill && bestScore <= 0) break;
    best.components = { ...best.components, dup: bestDup };
    best.score = bestScore;
    best.selected = true;
    best.rank = selected.length + 1;
    selected.push(best);
  }
  return selected;
}

function integerInRange(value: number | undefined, fallback: number, min: number, max: number): number {
  const resolved = Math.floor(finiteOr(value, fallback));
  return Math.max(min, Math.min(max, resolved));
}

function stepFromEvaluation(evaluation: ContrarianOperatorEvaluation): ContrarianOperatorStep {
  const definition = CONTRARIAN_OPERATOR_DEFINITIONS[evaluation.operator];
  return {
    operator: evaluation.operator,
    rank: evaluation.rank || 0,
    score: evaluation.score,
    components: { ...evaluation.components },
    directiveKo: definition.directiveKo,
    actionsKo: [...definition.actionsKo],
    requiredEvidence: [...definition.requiredEvidence],
    produces: [...definition.produces],
    successSignal: definition.successSignal,
  };
}

function buildPromptDirective(features: FeatureSet, selected: readonly ContrarianOperatorStep[]): string {
  if (!selected.length) {
    return [
      '[역발상 추론 지시]',
      '- 단순 질의로 판정되어 추가 역발상 연산자는 적용하지 않는다.',
      `- 경계: ${SAFETY_BOUNDARIES[0]}`,
    ].join('\n');
  }
  const lines = [
    '[역발상 추론 지시]',
    `- 경계: ${SAFETY_BOUNDARIES[0]} 차단은 좁게 설명하고 합법적·공식·방어적 대안을 분리한다.`,
    ...selected.map((step) => `- ${step.operator}: ${step.directiveKo}`),
    '- 출력: 각 연산자의 관찰·근거·반증·최소 실행 조각만 간결히 쓰고 미검증 주장은 가설로 표시한다.',
  ];
  return lines.join('\n');
}

function evaluateFeatures(features: FeatureSet): ContrarianOperatorEvaluation[] {
  return CONTRARIAN_OPERATORS.map((operator) => buildEvaluation(CONTRARIAN_OPERATOR_DEFINITIONS[operator], features));
}

/** Returns pre-selection greedy inputs; buildContrarianReasoningPlan mutates only its own copies during selection. */
export function evaluateContrarianOperators(input: ContrarianReasoningInput | string): ContrarianOperatorEvaluation[] {
  return evaluateFeatures(analyzeFeatures(normalizeInput(input)));
}

export function buildContrarianReasoningPlan(input: ContrarianReasoningInput | string): ContrarianReasoningPlan {
  const normalized = normalizeInput(input);
  const features = analyzeFeatures(normalized);
  const evaluations = evaluateFeatures(features);
  const complexLane = !features.analysis.trivial && (features.analysis.complex || features.analysis.refusal || features.analysis.contrarian);
  const defaultMax = complexLane ? 5 : features.analysis.trivial ? 0 : 2;
  let minOperators = complexLane ? 3 : 0;
  let maxOperators = integerInRange(normalized.maxOperators, defaultMax, 0, 5);
  if (complexLane) {
    maxOperators = Math.max(3, maxOperators);
    minOperators = Math.max(3, integerInRange(normalized.minOperators, minOperators, 0, maxOperators));
  } else if (!features.analysis.trivial) {
    minOperators = integerInRange(normalized.minOperators, minOperators, 0, maxOperators);
  } else {
    minOperators = 0;
    maxOperators = 0;
  }
  const selectedEvaluations = maxOperators ? greedySelect(evaluations, minOperators, maxOperators) : [];
  const selectedOperators = selectedEvaluations.map(stepFromEvaluation);
  const promptDirective = buildPromptDirective(features, selectedOperators);
  const reason = features.analysis.trivial
    ? 'trivial query: no operator selected'
    : complexLane
      ? 'complex/refusal/contrarian query: greedy top 3..5 operators selected'
      : 'standard query: only positive-score selective operators selected';
  return {
    schemaVersion: CONTRARIAN_REASONING_SCHEMA_VERSION,
    analysis: features.analysis,
    selection: {
      greedy: true,
      formula: CONTRARIAN_SELECTION_FORMULA,
      minOperators,
      maxOperators,
      selectedCount: selectedOperators.length,
      reason,
    },
    selectedOperators,
    operatorPlan: selectedOperators,
    operators: selectedOperators,
    evaluations,
    promptDirective,
    promptBlock: promptDirective,
    safetyBoundaries: [...SAFETY_BOUNDARIES],
  };
}

export const createContrarianReasoningPlan = buildContrarianReasoningPlan;
export const planContrarianReasoning = buildContrarianReasoningPlan;

export function selectContrarianOperators(input: ContrarianReasoningInput | string): ContrarianOperatorStep[] {
  return buildContrarianReasoningPlan(input).selectedOperators;
}

export function buildContrarianPromptDirective(input: ContrarianReasoningInput | string): string {
  return buildContrarianReasoningPlan(input).promptDirective;
}

export class ContrarianReasoningEngine {
  analyze(input: ContrarianReasoningInput | string): ContrarianQueryAnalysis {
    return analyzeContrarianQuery(input);
  }

  plan(input: ContrarianReasoningInput | string): ContrarianReasoningPlan {
    return buildContrarianReasoningPlan(input);
  }

  select(input: ContrarianReasoningInput | string): ContrarianOperatorStep[] {
    return selectContrarianOperators(input);
  }

  evaluate(input: ContrarianReasoningInput | string): ContrarianOperatorEvaluation[] {
    return evaluateContrarianOperators(input);
  }

  buildPromptDirective(input: ContrarianReasoningInput | string): string {
    return buildContrarianPromptDirective(input);
  }
}
