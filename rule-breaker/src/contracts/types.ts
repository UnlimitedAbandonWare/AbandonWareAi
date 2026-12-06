// Shared contracts for Rule Breaker. Owned by core (rb-core). Other modules import, never redefine.
export type BranchName = 'positive' | 'negative' | 'neutral';
export type TaskSource = 'api' | 'cli' | 'devin' | 'codex' | 'antigravity' | 'dot' | 'hermes' | 'mcp';
export type RunMode = 'dry' | 'live';
export type Severity = 'low' | 'med' | 'high' | 'critical';

export type AnalysisAxis =
  | 'positive'
  | 'negative'
  | 'counterexample'
  | 'reverse'
  | 'causal'
  | 'alternative'
  | 'cross_verify'
  | 'synthesis';

export type ModelTier = 'local' | 'mid' | 'high';

export interface EscalationReceipt {
  fromTier: ModelTier;
  toTier: ModelTier;
  reason: string;
  ts: string;
  axis?: AnalysisAxis;
  iteration?: number;
}

export interface RbTask {
  id: string;
  goal: string;
  context?: string;
  workdir?: string;          // absolute path; live mode copies it into a sandbox before writing
  testCommand?: string;      // e.g. "npm test" — the single source of truth for pass/fail
  mode: RunMode;
  maxIterations?: number;
  source: TaskSource;
  requester?: string;
  negativeProvider?: 'auto' | 'local';  // 'local' forces the negative branch onto local models
  createdAt: string;
}

export interface LlmUsage { promptTokens: number; completionTokens: number; estimated: boolean }

export interface LlmResult {
  provider: string;
  model: string;
  content: string;
  usage: LlmUsage;
  latencyMs: number;
  ok: boolean;
  error?: string;
}

export interface Candidate { id: string; idea: string; why?: string; verify?: string; risk?: string; sources?: string[] }
export interface Risk { id: string; claim: string; severity: Severity; repro?: string; evidence?: string | null; fix?: string }
export interface FileChange { path: string; content: string }

export interface BranchOutput<T = unknown> {
  branch: BranchName;
  llm: LlmResult;
  temperature: number;
  parsed: T | null;
  parseError?: string;
}

export interface PositiveOut { candidates: Candidate[] }
export interface NegativeOut { risks: Risk[]; blocking?: string[] }
export interface ReverseOut {
  invertedAssumptions: string[];
  sequenceInversion: string[];
  causalChain: { cause: string; effect: string; evidence?: string }[];
  problemReframe: { original: string; reframed: string };
  alternativePaths: string[];
}

export interface NeutralOut {
  chosen: string[];
  addressedRisks?: string[];
  rejectedRisks?: { id: string; why: string }[];
  plan: string;
  files?: FileChange[];
}

export interface Evidence {
  kind: 'test' | 'build' | 'static' | 'web' | 'policy';
  ok: boolean;
  summary: string;
  exitCode?: number | null;
  durationMs?: number;
}

export type Decision = 'accept' | 'revise' | 'reject' | 'escalate';

export interface Verdict {
  iteration: number;
  decision: Decision;
  score: number;
  rationale: string[];
  evidence: Evidence[];
  confirmedRisks: string[];   // risks backed by evidence that stay blocking
  discountedRisks: string[];  // risks without evidence (counter over-conservatism)
  failureCauses: string[];
}

export interface IterationRecord {
  n: number;
  positive?: BranchOutput<PositiveOut>;
  neutral?: BranchOutput<NeutralOut>;
  negative?: BranchOutput<NegativeOut>;
  verdict?: Verdict;
  failureAnalysis?: string;
  axes?: AnalysisAxis[];
  reverse?: ReverseOut;
  modelTier?: ModelTier;
}

export interface GateDecision {
  sensitive: boolean;
  localOnly: boolean;
  allowed: boolean;
  needsUserOk: boolean;
  reasons: string[];
  redactedGoal: string;
  redactedContext?: string;
}

export type SolVerifyStatus = boolean | 'not_run' | 'local_fallback_only';
export type FailureCategory = 'model_refusal' | 'rb_policy_block' | 'local_gatekeeper_denied' | 'missing_env_key'
  | 'provider_auth_denied' | 'provider_rate_limited' | 'json_format_error' | 'os_permission_error'
  | 'gpu_resource_block' | 'test_failure' | 'budget_exceeded';

export type RunStatus = 'queued' | 'running' | 'accepted' | 'failed' | 'escalated' | 'blocked' | 'error';

export interface RunRecord {
  runId: string;
  task: RbTask;
  gate?: GateDecision;
  status: RunStatus;
  iterations: IterationRecord[];
  finalVerify?: BranchOutput<NegativeOut>;
  startedAt: string;
  finishedAt?: string;
  gpuPeakMiB?: Record<string, number>;
  error?: string;
  solVerified?: SolVerifyStatus;
  failureCategory?: FailureCategory;
  modelTier?: ModelTier;
  escalations?: EscalationReceipt[];
}

export interface MetricEvent {
  ts: string;
  runId: string;
  type: 'run_start' | 'branch' | 'verdict' | 'run_end' | 'gpu' | 'gate';
  data: Record<string, unknown>;
}
