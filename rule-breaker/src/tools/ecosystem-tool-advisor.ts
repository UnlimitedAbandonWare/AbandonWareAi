/**
 * Pure AbandonWareAi ecosystem capability advisor.
 *
 * The advisor has no network, filesystem, provider, or Nest dependency.  It maps
 * a technical/API/automation request onto existing capabilities so a caller can
 * reuse the owning implementation instead of inventing a parallel stack or
 * refusing an in-scope request merely because the first shape looks unfamiliar.
 */

export type EcosystemQueryKind = 'technical' | 'api' | 'automation' | 'retrieval'
  | 'orchestration' | 'observability' | 'security';

export type EcosystemCapabilityKind = 'backend-service' | 'retrieval' | 'knowledge-graph'
  | 'mcp-automation' | 'connector' | 'offload' | 'cli-automation' | 'test-automation'
  | 'observability' | 'security' | 'search';

export type EcosystemEntryPointType = 'java-class' | 'typescript-module' | 'mcp-tool'
  | 'http-endpoint' | 'cli' | 'script' | 'connector' | 'configuration';

export interface EcosystemEntryPoint {
  type: EcosystemEntryPointType;
  name: string;
  reference: string;
  usage: string;
}

export interface EcosystemCapabilitySignal {
  phrase: string;
  weight: number;
  kinds?: readonly EcosystemQueryKind[];
}

export interface EcosystemCapability {
  id: string;
  name: string;
  kind: EcosystemCapabilityKind;
  queryKinds: readonly EcosystemQueryKind[];
  summary: string;
  whenToUse: string;
  reuseInsteadOf: string;
  entryPoints: readonly EcosystemEntryPoint[];
  reusePlan: readonly string[];
  cautions: readonly string[];
  signals: readonly EcosystemCapabilitySignal[];
}

export interface EcosystemAdviceInput {
  query?: string;
  text?: string;
  goal?: string;
  context?: string;
  testCommand?: string;
  kindHints?: readonly string[];
}

export interface EcosystemAdviceOptions {
  maxResults?: number;
  minConfidence?: number;
  includeLowConfidence?: boolean;
  capabilityFilter?: readonly string[];
}

export interface EcosystemSignalMatch {
  signal: string;
  weight: number;
  matchedAs: 'exact-phrase' | 'all-terms' | 'partial-terms' | 'term';
  matchedText: string;
}

export interface EcosystemCapabilityRecommendation {
  capabilityId: string;
  name: string;
  kind: EcosystemCapabilityKind;
  confidence: number;
  score: number;
  matchedTerms: string[];
  matchDetails: EcosystemSignalMatch[];
  kindAffinity: EcosystemQueryKind[];
  reasons: string[];
  firstStep: string;
  reusePlan: string[];
  entryPoints: EcosystemEntryPoint[];
  cautions: string[];
  capability: EcosystemCapability;
}

export interface FalseRefusalGuard {
  shouldRefuse: false;
  avoidFalseRefusal: boolean;
  rationale: string;
  suggestedResponse: string;
}

export interface EcosystemAdvice {
  query: string;
  normalizedQuery: string;
  queryKinds: EcosystemQueryKind[];
  reuseRecommended: boolean;
  reinventingRisk: 'low' | 'medium' | 'high';
  recommendations: EcosystemCapabilityRecommendation[];
  primaryRecommendation?: EcosystemCapabilityRecommendation;
  falseRefusalGuard: FalseRefusalGuard;
  unmatchedNeeds: string[];
  summary: string;
}

const entry = (type: EcosystemEntryPointType, name: string, reference: string, usage: string): EcosystemEntryPoint =>
  ({ type, name, reference, usage });

const sig = (phrase: string, weight: number, kinds?: readonly EcosystemQueryKind[]): EcosystemCapabilitySignal =>
  ({ phrase, weight, kinds });

export const ECOSYSTEM_CAPABILITIES: readonly EcosystemCapability[] = Object.freeze([
  {
    id: 'springboot-langchain4j-services',
    name: 'AbandonWareAi Spring Boot + LangChain4j 1.0.1 services',
    kind: 'backend-service',
    queryKinds: ['technical', 'api'],
    summary: 'Owning Java/Spring backend for /chat, provider routing, ChatModel use, and REST API changes.',
    whenToUse: 'A request asks for Java, Spring Boot, REST endpoints, /chat behavior, or LangChain4j-backed model orchestration.',
    reuseInsteadOf: 'a new backend framework, a parallel chat service, or an ad hoc provider client',
    entryPoints: [
      entry('java-class', 'ChatWorkflow', 'main/java/com/example/lms/service/ChatWorkflow.java', 'Extend the existing chat/model orchestration flow rather than creating a second pipeline.'),
      entry('java-class', 'ChatApiController', 'main/java/com/example/lms/api/ChatApiController.java', 'Add or adjust REST API behavior in the owning controller surface.'),
      entry('configuration', 'Java 17 source compatibility', 'build.gradle.kts', 'Keep Java source compatibility at Java 17.'),
      entry('configuration', 'LangChain4j dependency pin', 'dev.langchain4j:1.0.1', 'Keep every dev.langchain4j dependency exactly on the pinned 1.0.1 line.'),
    ],
    reusePlan: [
      'Locate the owning controller/service seam before adding an endpoint or model branch.',
      'Preserve the existing Spring Boot version, property names, secret flow, and LangChain4j 1.0.1 API usage.',
      'Keep Java 17 source compatibility and the dev.langchain4j:1.0.1 dependency pin.',
      'Use the established fail-soft provider behavior and focused tests for the touched seam.',
    ],
    cautions: [
      'Do not create a parallel web framework or duplicate provider abstraction.',
      'Do not weaken authentication, secret redaction, or disabled-provider diagnostics.',
    ],
    signals: [
      sig('langchain4j 1.0.1', 16), sig('langchain4j', 12), sig('spring boot', 10),
      sig('랭체인4j', 12),
      sig('spring controller', 8), sig('spring service', 8), sig('java backend', 7),
      sig('chatworkflow', 10), sig('chat service', 8), sig('chat api', 8), sig('/chat', 5),
      sig('rest controller', 7), sig('rest api', 6), sig('api endpoint', 5), sig('http endpoint', 5),
      sig('provider routing', 7), sig('chat model', 7), sig('abandonwareai', 8), sig('backend service', 4),
    ],
  },
  {
    id: 'hybrid-retriever-rag',
    name: 'HybridRetriever retrieval pipeline',
    kind: 'retrieval',
    queryKinds: ['technical', 'api', 'retrieval'],
    summary: 'Existing BM25/vector/hybrid retrieval with reranking, citations, metadata, and fail-soft branch behavior.',
    whenToUse: 'A request involves RAG, semantic/lexical retrieval, vector+BM25 fusion, citations, document chunks, or reranking.',
    reuseInsteadOf: 'a new vector search service, a one-off retrieval prompt concatenation, or fabricated search results',
    entryPoints: [
      entry('java-class', 'HybridRetriever', 'main/java/com/example/lms/service/rag/HybridRetriever.java', 'Reuse the existing hybrid retrieval, fusion, rerank, metadata, and fail-soft implementation.'),
      entry('java-class', 'LangChainRAGService', 'main/java/com/example/lms/service/rag/LangChainRAGService.java', 'Use the existing LangChain4j retrieval service/adapters when integrating retrieved content.'),
    ],
    reusePlan: [
      'Model the retrieval need as a query/metadata change in the existing retriever chain first.',
      'Use loopback POST /api/rag/query for KG+BM25 grounding with useKg: true and useBm25: true.',
      'Preserve citation and trace metadata through retrieval instead of concatenating prompt text ad hoc.',
      'Verify empty, timeout, missing-key, and provider-disabled cases as fail-soft outcomes.',
    ],
    cautions: [
      'Never emit fake retrieval or web-search results when evidence is unavailable.',
      'Retired provider adapters are not reusable fallback paths.',
    ],
    signals: [
      sig('hybridretriever', 16), sig('hybrid retriever', 16), sig('hybrid retrieval', 14),
      sig('retrieval augmented generation', 11), sig('rag retrieval', 10), sig('rag', 6),
      sig('하이브리드리트리버', 16), sig('래그', 8),
      sig('bm25', 9), sig('vector search', 9), sig('embedding retrieval', 9), sig('semantic search', 8),
      sig('lexical search', 7), sig('document chunk', 6), sig('document chunks', 6), sig('citation', 5),
      sig('citations', 5), sig('rerank', 7), sig('reranking', 7), sig('cross encoder', 7),
      sig('retrieval handler', 6), sig('knowledge base search', 6), sig('content retriever', 7),
    ],
  },
  {
    id: 'knowledge-graph-handler',
    name: 'KnowledgeGraphHandler GraphRAG evidence path',
    kind: 'knowledge-graph',
    queryKinds: ['technical', 'api', 'retrieval'],
    summary: 'Existing entity/relationship and graph-neighborhood retrieval for GraphRAG-style multi-hop evidence.',
    whenToUse: 'A request mentions a knowledge graph, entities, relationships, graph evidence, neighborhood expansion, or multi-hop retrieval.',
    reuseInsteadOf: 'a new graph database client, a bespoke entity linker, or a second GraphRAG retriever',
    entryPoints: [
      entry('java-class', 'KnowledgeGraphHandler', 'main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java', 'Reuse entity/relationship graph retrieval and its fail-soft tracing contract.'),
      entry('java-class', 'KnowledgeGraphRetrievalHandler', 'main/java/com/example/lms/service/rag/handler/KnowledgeGraphRetrievalHandler.java', 'Integrate through the existing retrieval-handler chain where graph activation is already gated.'),
    ],
    reusePlan: [
      'Check graph activation and existing handler-chain ordering before adding a graph query feature.',
      'For KG+BM25 grounding, use loopback POST /api/rag/query with useKg: true and useBm25: true. Check that the response contains graph evidence before citing it.',
      'Represent evidence as typed retrieval content with traceable provenance and dependency failure classification.',
      'Exercise sparse, disabled, and dependency-failure graph paths instead of assuming graph data exists.',
    ],
    cautions: [
      'Do not bypass the retrieval chain or silently swallow graph dependency failures.',
      'Graph expansion must stay bounded; uncontrolled multi-hop traversal is not reuse.',
    ],
    signals: [
      sig('knowledgegraphhandler', 16), sig('knowledge graph handler', 16), sig('knowledge graph', 12),
      sig('graphrag', 12), sig('graph rag', 12), sig('graph retrieval', 10), sig('graph evidence', 8),
      sig('그래프래그', 12),
      sig('entity relationship', 8), sig('entity relationships', 8), sig('relationship query', 7),
      sig('multi hop', 8), sig('multihop', 8), sig('graph neighborhood', 8), sig('neighborhood expansion', 7),
      sig('seeded graph', 7), sig('ontology', 5), sig('entity linking', 6),
    ],
  },
  {
    id: 'rule-breaker-mcp-stdio',
    name: 'Rule Breaker MCP stdio tools',
    kind: 'mcp-automation',
    queryKinds: ['technical', 'api', 'automation', 'orchestration', 'observability'],
    summary: 'Existing JSON-RPC/MCP stdio bridge exposing rb_run, rb_get, rb_metrics, and rb_health.',
    whenToUse: 'A request asks an MCP client or automation workflow to start, inspect, measure, or health-check Rule Breaker runs.',
    reuseInsteadOf: 'another RPC server, bespoke run polling, or direct mutation of run records',
    entryPoints: [
      entry('typescript-module', 'MCP stdio server', 'rule-breaker/src/cli/mcp-stdio.ts', 'Reuse handleRpc/createHttpBackend and the registered tool schemas.'),
      entry('mcp-tool', 'rb_run', 'rb_run', 'Start a three-way positive/negative/neutral run with a goal, mode, workdir, and testCommand.'),
      entry('mcp-tool', 'rb_get', 'rb_get', 'Fetch a run record by runId instead of reimplementing polling state.'),
      entry('mcp-tool', 'rb_metrics', 'rb_metrics', 'Read the metrics summary for rates, causes, tokens, and GPU peaks.'),
      entry('mcp-tool', 'rb_health', 'rb_health', 'Read service health and queue status before automation depends on the service.'),
      entry('cli', 'rb mcp', 'node dist/cli/rb.js mcp', 'Launch the existing stdio bridge for an MCP-capable caller.'),
    ],
    reusePlan: [
      'Choose the smallest MCP tool that answers the automation need: run, get, metrics, or health.',
      'Pass goal/workdir/testCommand through rb_run rather than encoding parallel execution semantics in a client.',
      'For async runs use rb_health -> rb_run(wait:false) -> rb_get(runId). Poll with the returned runId while queued or running and stop at a terminal status.',
      'Validate errors as JSON-RPC/tool responses and never retry provider authentication failures.',
    ],
    cautions: [
      'Live mode remains sandboxed; MCP exposure does not grant write authority outside the run contract.',
      'Do not read auth files or provider credentials while preparing a run.',
    ],
    signals: [
      sig('rb run', 16), sig('rb_run', 16), sig('rb get', 15), sig('rb_get', 15),
      sig('rb metrics', 15), sig('rb_metrics', 15), sig('rb health', 15), sig('rb_health', 15),
      sig('mcp stdio', 15), sig('mcp tool', 10), sig('mcp tools', 10), sig('json rpc', 9),
      sig('rule breaker', 10), sig('three way', 8), sig('positive negative neutral', 9),
      sig('엠씨피', 10), sig('룰브레이커', 10),
      sig('self fix loop', 9), sig('arbiter', 7), sig('run record', 6), sig('automation run', 6),
    ],
  },
  {
    id: 'agent-connector-registry',
    name: 'Rule Breaker agent connector registry',
    kind: 'connector',
    queryKinds: ['api', 'automation', 'orchestration'],
    summary: 'Registered inbound/outbound connector contract for devin, codex, antigravity, dot, and hermes.',
    whenToUse: 'A request is about normalizing agent submissions, listing connector instructions, or choosing a handoff lane.',
    reuseInsteadOf: 'new agent-specific endpoints or undocumented paste/handoff formats',
    entryPoints: [
      entry('typescript-module', 'CONNECTORS', 'rule-breaker/src/connectors/connectors.ts', 'Reuse the registered connector list and normalization contract.'),
      entry('typescript-module', 'AgentConnector', 'rule-breaker/src/connectors/connector.types.ts', 'Extend the existing inbound/describe/delegate connector shape when a connector owner approves it.'),
      entry('http-endpoint', 'connector run endpoint', 'POST /connectors/<agent>/runs?wait=true', 'Submit normalized work through the existing loopback connector surface.'),
    ],
    reusePlan: [
      'Identify the owning agent lane first, then use that connector normalization instead of a new endpoint.',
      'Preserve nested/local-provider flags and per-connector iteration caps.',
      'Return instruction-file references so callers can follow the approved handoff contract.',
    ],
    cautions: [
      'Connector exposure is loopback-only and does not weaken the owning agent’s account or write boundary.',
      'Do not auto-drive Antigravity official sessions or reuse their OAuth material.',
    ],
    signals: [
      sig('connector registry', 15), sig('agent connector', 13), sig('agent connectors', 13),
      sig('커넥터', 10),
      sig('connectors', 7), sig('inbound normalize', 8), sig('outbound delegate', 8),
      sig('agent handoff', 8), sig('handoff lane', 7), sig('instruction file', 6),
      sig('devin codex antigravity dot hermes', 12),
    ],
  },
  {
    id: 'connector-antigravity',
    name: 'Antigravity connector lane',
    kind: 'connector',
    queryKinds: ['api', 'automation', 'orchestration'],
    summary: 'Bounded Antigravity-oriented connector metadata with account-protection boundaries.',
    whenToUse: 'A request explicitly mentions Antigravity/agy coordination or review handoff.',
    reuseInsteadOf: 'external automation that types into, launches, or reuses Antigravity account sessions',
    entryPoints: [
      entry('connector', 'antigravity connector', 'rule-breaker/src/connectors/antigravity.connector.ts', 'Use connector normalization/listing only inside the approved boundary.'),
      entry('script', 'orchestra handoff', 'scripts/orchestra_paste.py', 'Prepare a user-mediated official-session handoff when Antigravity review is requested.'),
    ],
    reusePlan: [
      'Keep Antigravity work user-mediated in official sessions.',
      'Use the connector for bounded inbound metadata and never automate account authentication or window input.',
    ],
    cautions: [
      '401/403/429 or account-limit evidence never justifies account switching, credential reuse, or limit bypass.',
    ],
    signals: [
      sig('antigravity connector', 16), sig('antigravity', 12), sig('agy', 6),
      sig('official session', 7), sig('ide handoff', 6), sig('orchestra paste', 7),
    ],
  },
  {
    id: 'connector-codex',
    name: 'Codex/SOL connector lane',
    kind: 'connector',
    queryKinds: ['api', 'automation', 'orchestration'],
    summary: 'Codex connector path for SOL review, nested lanes, and gated codex exec coordination.',
    whenToUse: 'A request mentions Codex, SOL verification, codex exec, nested runs, or ChatGPT OAuth-lane orchestration.',
    reuseInsteadOf: 'ungated codex process launches or direct reads of CLI authentication files',
    entryPoints: [
      entry('connector', 'codex connector', 'rule-breaker/src/connectors/codex.connector.ts', 'Use the connector normalization and nested-lane handling.'),
      entry('typescript-module', 'codex oauth provider', 'rule-breaker/src/llm/codex-oauth.provider.ts', 'Use the gated provider path; the CLI owns the credential.'),
    ],
    reusePlan: [
      'Start Codex work only through the approved gate and connector lane.',
      'Preserve nested=true or x-rb-nested handling so dependent reviews use the local negative provider.',
    ],
    cautions: [
      'Never read ~/.codex/auth.json or retry authentication/quota failures.',
    ],
    signals: [
      sig('codex connector', 16), sig('codex exec', 9), sig('codex oauth', 9), sig('codex', 8),
      sig('sol 6.2', 8), sig('gpt 6.2 sol', 9), sig('nested run', 7), sig('nested lane', 7),
      sig('chatgpt oauth', 7), sig('sol verification', 7),
    ],
  },
  {
    id: 'connector-dot',
    name: 'dot connector/channel lane',
    kind: 'connector',
    queryKinds: ['api', 'automation', 'orchestration'],
    summary: 'dot connector for channel-line delegation and inbox/status coordination.',
    whenToUse: 'A request involves dot, Grok/dot channel reporting, inbox coordination, or a one-line completion handoff.',
    reuseInsteadOf: 'free-form parallel channel writers or untracked status messages',
    entryPoints: [
      entry('connector', 'dot connector', 'rule-breaker/src/connectors/dot.connector.ts', 'Use the connector normalize/delegate hook instead of ad hoc channel writes.'),
      entry('script', 'GROK_DOT_CHANNEL', 'C:/Users/nninn/Downloads/GROK_DOT_CHANNEL.md', 'The existing channel receives exactly one scoped completion line when a run contract requires it.'),
    ],
    reusePlan: [
      'Normalize dot-originated requests through the connector and preserve requester/source metadata.',
      'Use the delegate hook/channel format only after evidence-backed completion or an honest blocker verdict.',
    ],
    cautions: [
      'Do not rewrite other agents’ ledger rows or use the channel as a substitute for verification.',
    ],
    signals: [
      sig('dot connector', 16), sig('dot', 5), sig('channel line', 8), sig('grok dot channel', 9),
      sig('inbox coordination', 7), sig('status coordination', 7), sig('delegate hook', 7),
    ],
  },
  {
    id: 'connector-hermes',
    name: 'Hermes connector lane',
    kind: 'connector',
    queryKinds: ['api', 'automation', 'orchestration'],
    summary: 'Hermes-facing connector and MCP/CLI submission path for external orchestrators.',
    whenToUse: 'A request mentions Hermes submitting work, consuming run output, or coordinating through MCP/CLI.',
    reuseInsteadOf: 'a parallel orchestration API or direct queue mutation',
    entryPoints: [
      entry('connector', 'hermes connector', 'rule-breaker/src/connectors/hermes.connector.ts', 'Use Hermes-specific normalization, caps, and nested-lane handling.'),
      entry('http-endpoint', 'Hermes run endpoint', 'POST /connectors/hermes/runs?wait=true', 'Submit normalized Hermes work through the existing loopback endpoint.'),
    ],
    reusePlan: [
      'Use the Hermes connector’s iteration caps and source/requester preservation.',
      'Return runId/status or the waited run record according to the existing wait flag contract.',
    ],
    cautions: [
      'Do not expose the service beyond loopback or bypass nested-provider isolation.',
    ],
    signals: [
      sig('hermes connector', 16), sig('hermes', 9), sig('external orchestrator', 7),
      sig('orchestrator submission', 7), sig('hermes run', 9),
    ],
  },
  {
    id: 'devin-offload',
    name: 'Managed Devin offload lane',
    kind: 'offload',
    queryKinds: ['technical', 'automation', 'orchestration'],
    summary: 'Managed, bounded Devin delegation for scoped implementation, documentation, tests, and independent verification.',
    whenToUse: 'A request asks to offload bounded work, use a Devin worker/fleet, or prepare a scoped implementation brief.',
    reuseInsteadOf: 'unbounded background agents, duplicate fleet orchestration, or unverified completion claims',
    entryPoints: [
      entry('script', 'devin dispatch', 'scripts/devin_dispatch.ps1', 'Use the existing managed queue and live admission path for Devin work.'),
      entry('connector', 'devin connector', 'rule-breaker/src/connectors/connectors.ts', 'Use the base devin connector for Rule Breaker-visible normalization.'),
      entry('script', 'fleet orchestration', 'scripts/devin_fleet_orchestrate.py', 'Use the existing fleet validation/launch/status/finalize workflow when a multi-worker lane is authorized.'),
    ],
    reusePlan: [
      'Bound the goal, allowed files, acceptance checks, evidence folder, and no-retry auth rules before offload.',
      'Use live admission and exact run/session IDs; preserve existing work when provider admission is unfavorable.',
      'Judge completion by channel evidence and fresh focused test output, not process exit alone.',
    ],
    cautions: [
      'Paid/model fallback and cross-account routing are not automatic reuse paths.',
      'Never repeat 401/403/429 calls or expand write scope to make a worker fit.',
    ],
    signals: [
      sig('devin offload', 16), sig('managed devin', 13), sig('devin fleet', 12), sig('devin dispatch', 11),
      sig('devin worker', 10), sig('devin', 8), sig('offload bounded', 11), sig('bounded offload', 11),
      sig('delegation brief', 9), sig('paste devin', 9), sig('scoped implementation', 7),
      sig('worker fleet', 7), sig('external implementation', 6),
    ],
  },
  {
    id: 'python-cli-helpers',
    name: 'Python and PowerShell CLI helper ecosystem',
    kind: 'cli-automation',
    queryKinds: ['technical', 'automation'],
    summary: 'Existing local Python/PowerShell helper scripts for bounded search, DB, memory, coordination, verification, and maintenance automation.',
    whenToUse: 'A request asks to automate a local operational workflow with a CLI/script rather than adding a service or daemon.',
    reuseInsteadOf: 'a new daemon, shell framework, or one-off automation script duplicating an existing helper',
    entryPoints: [
      entry('script', 'db_agent.py', 'scripts/db_agent.py', 'Use for approved local lmsdb reads/writes instead of inventing database access.'),
      entry('script', 'dot_tool_pick.py', 'scripts/dot_tool_pick.py', 'Use for tool/context selection when the workflow is already covered.'),
      entry('script', 'memsync.py', 'scripts/memsync.py', 'Use existing memory coordination instead of parallel inbox formats.'),
      entry('script', 'safe search/triage helpers', 'scripts/', 'Prefer reviewed bounded helpers for search, verification, or local operational automation.'),
    ],
    reusePlan: [
      'Search the existing helper surface first and compose the smallest CLI that already owns the operation.',
      'Keep automation local, bounded, redacted, and explicit about exit codes and evidence files.',
      'Prefer one-shot scripts over new daemons unless a standing service already owns the need.',
    ],
    cautions: [
      'Do not read .env/secret files, perform git writes, or mutate protected ledgers from a helper.',
      'A CLI helper is not approval for production deployment or scheduler installation.',
    ],
    signals: [
      sig('python cli', 15), sig('python helper', 13), sig('python script', 10), sig('cli helper', 12),
      sig('command line helper', 10), sig('powershell automation', 11), sig('powershell script', 9),
      sig('batch automation', 9), sig('script automation', 9), sig('local script', 8),
      sig('scheduled task', 7), sig('db agent py', 10), sig('db_agent.py', 10), sig('memsync', 7),
      sig('dot tool pick', 8), sig('python b', 6), sig('automate local', 7), sig('local automation', 8),
    ],
  },
  {
    id: 'rule-breaker-sandbox-runner',
    name: 'Rule Breaker sandbox runner',
    kind: 'test-automation',
    queryKinds: ['technical', 'automation'],
    summary: 'Existing sandbox copy, patch application, and focused test execution boundary for live self-fix runs.',
    whenToUse: 'A request needs code changes tested without writing the original workdir or wants pass/fail evidence inside Rule Breaker.',
    reuseInsteadOf: 'direct source mutation during a run or an unguarded shell test harness',
    entryPoints: [
      entry('typescript-module', 'SandboxRunnerService', 'rule-breaker/src/tools/sandbox-runner.service.ts', 'Reuse sandbox preparation, traversal/symlink refusal, secret exclusion, and test evidence capture.'),
    ],
    reusePlan: [
      'Prepare an isolated sandbox copy, apply only scoped files, then run the trusted test command.',
      'Keep .env and secret material out of copies and preserve original workdir preimages.',
    ],
    cautions: [
      'Do not kill processes or weaken path-traversal protections to make a test pass.',
    ],
    signals: [
      sig('sandbox runner', 15), sig('sandbox', 8), sig('test command', 8), sig('live mode', 7),
      sig('self fix run', 8), sig('patch test', 7), sig('verify patch', 7), sig('isolated test', 7),
      sig('workdir copy', 7), sig('test evidence', 7),
    ],
  },
  {
    id: 'rule-breaker-observability',
    name: 'Rule Breaker health and metrics observability',
    kind: 'observability',
    queryKinds: ['api', 'automation', 'observability'],
    summary: 'Existing health, queue, metrics summary, events, and GPU sampling surfaces.',
    whenToUse: 'A request asks whether Rule Breaker is healthy, what ran, why failures cluster, or how automation should inspect status.',
    reuseInsteadOf: 'scraping logs as the primary interface or inventing a second metrics store',
    entryPoints: [
      entry('typescript-module', 'MetricsService', 'rule-breaker/src/metrics/metrics.service.ts', 'Reuse events.jsonl-backed metrics summaries.'),
      entry('http-endpoint', 'health endpoint', 'GET /health', 'Check loopback service health before submitting dependent automation.'),
      entry('http-endpoint', 'metrics summary', 'GET /metrics/summary', 'Read aggregate rates, causes, tokens, and GPU peaks.'),
    ],
    reusePlan: [
      'Check health before a dependent run and use rb_metrics/metrics summary for aggregate evidence.',
      'Treat metrics as evidence for triage, not as proof that an individual run passed its acceptance test.',
    ],
    cautions: [
      'Metrics may contain redacted diagnostics only; do not add secret-bearing raw payloads.',
    ],
    signals: [
      sig('metrics summary', 13), sig('rb metrics', 12), sig('health endpoint', 10), sig('rb health', 12),
      sig('queue status', 9), sig('gpu metrics', 9), sig('observability', 7), sig('events jsonl', 8),
      sig('failure causes', 7), sig('service health', 8), sig('monitoring', 6),
    ],
  },
  {
    id: 'secret-gate-policy',
    name: 'Secret gate and hard policy boundary',
    kind: 'security',
    queryKinds: ['technical', 'api', 'automation', 'security'],
    summary: 'Existing redaction, sensitive-topic detection, localOnly routing, hardDeny, and needsUserOk enforcement.',
    whenToUse: 'A request touches credentials, tokens, auth, permissions, sensitive data, dangerous shell operations, or provider failure handling.',
    reuseInsteadOf: 'custom secret regexes, unredacted diagnostics, or policy bypasses',
    entryPoints: [
      entry('typescript-module', 'SecretGateService', 'rule-breaker/src/policy/secret-gate.service.ts', 'Reuse redaction and sensitive-task routing before external/provider calls.'),
      entry('configuration', 'hardDeny/needsUserOk', 'rule-breaker/rb.config.json', 'Use the existing policy lists for dangerous or approval-bound operations.'),
    ],
    reusePlan: [
      'Redact before branch/provider calls and keep sensitive work localOnly.',
      'Classify missing key, auth denied, rate limit, disabled, empty, and timeout outcomes distinctly without retrying auth failures.',
    ],
    cautions: [
      'Never print, copy, or read secret files/API keys while advising implementation.',
      'A policy match is a boundary to honor, not a problem to route around.',
    ],
    signals: [
      sig('secret gate', 15), sig('credential', 8), sig('credentials', 8), sig('api key', 8),
      sig('token', 6), sig('auth', 5), sig('oauth', 7), sig('redaction', 9), sig('redact', 8),
      sig('hard deny', 9), sig('needs user ok', 9), sig('localonly', 8), sig('local only', 8),
      sig('sensitive data', 7), sig('permission', 5), sig('provider auth denied', 8),
    ],
  },
  {
    id: 'approved-web-search',
    name: 'Approved SearXNG web search path',
    kind: 'search',
    queryKinds: ['technical', 'api', 'retrieval'],
    summary: 'Managed SearXNG JSON search restricted to reviewed braveapi/wikipedia engines for positive exploration.',
    whenToUse: 'A request explicitly needs public web facts inside Rule Breaker positive exploration.',
    reuseInsteadOf: 'unofficial HTML adapters, unreviewed engine selectors, or fabricated citations',
    entryPoints: [
      entry('typescript-module', 'WebSearchService', 'rule-breaker/src/tools/web-search.service.ts', 'Reuse the approved-engine config check and JSON search adapter.'),
    ],
    reusePlan: [
      'Confirm server-side engine names/modules are approved before configuring a search instance.',
      'Return no hits when search is unconfigured or unapproved rather than fabricating evidence.',
    ],
    cautions: [
      'Public web research must not carry secrets or private prompts into outbound queries.',
    ],
    signals: [
      sig('web search', 10), sig('searxng', 13), sig('braveapi', 9), sig('wikipedia', 6),
      sig('public web facts', 8), sig('search results', 6), sig('json search', 7),
    ],
  },
]);

const QUERY_KIND_SIGNALS: Record<EcosystemQueryKind, readonly EcosystemCapabilitySignal[]> = {
  technical: [
    sig('implement', 5), sig('build', 4), sig('debug', 5), sig('fix', 4), sig('refactor', 5),
    sig('typescript', 5), sig('java', 5), sig('class', 3), sig('module', 3), sig('service', 3), sig('test', 3),
    sig('랭체인4j', 5),
  ],
  api: [
    sig('api', 6), sig('rest', 6), sig('endpoint', 6), sig('http', 5), sig('controller', 5),
    sig('post', 3), sig('get', 3), sig('json rpc', 5), sig('mcp', 5), sig('webhook', 5), sig('integration', 4),
    sig('엠씨피', 5),
  ],
  automation: [
    sig('automation', 7), sig('automate', 7), sig('workflow', 6), sig('schedule', 5), sig('scheduled', 5),
    sig('cli', 5), sig('script', 5), sig('batch', 4), sig('run', 3), sig('delegate', 5), sig('offload', 6),
    sig('agent', 4), sig('loop', 3), sig('handoff', 5),
    sig('룰브레이커', 5),
  ],
  retrieval: [
    sig('retrieval', 7), sig('retrieve', 6), sig('rag', 6), sig('search', 5), sig('embedding', 6),
    sig('vector', 6), sig('bm25', 7), sig('citation', 5), sig('knowledge graph', 7), sig('graph', 4), sig('rerank', 6),
    sig('래그', 6), sig('그래프래그', 7), sig('하이브리드리트리버', 7),
  ],
  orchestration: [
    sig('orchestration', 7), sig('orchestrator', 7), sig('connector', 7), sig('handoff', 6), sig('delegate', 6),
    sig('offload', 7), sig('fleet', 6), sig('lane', 4), sig('agent coordination', 7), sig('mcp', 4),
    sig('커넥터', 7), sig('엠씨피', 4),
  ],
  observability: [
    sig('metrics', 7), sig('health', 7), sig('monitoring', 6), sig('observability', 7), sig('status', 4),
    sig('diagnostic', 5), sig('diagnostics', 5), sig('trace', 4), sig('events', 4),
  ],
  security: [
    sig('secret', 7), sig('credential', 7), sig('credentials', 7), sig('token', 6), sig('auth', 6),
    sig('oauth', 7), sig('permission', 5), sig('redaction', 7), sig('policy', 5), sig('sensitive', 5),
  ],
};

const VALID_QUERY_KINDS = new Set<EcosystemQueryKind>([
  'technical', 'api', 'automation', 'retrieval', 'orchestration', 'observability', 'security',
]);

const ACTION_TOKENS = new Set([
  'implement', 'build', 'create', 'write', 'develop', 'automate', 'integrate', 'expose', 'add',
  'fix', 'refactor', 'debug', 'ship', 'design', 'extend', 'wire', 'migrate',
]);

const KOREAN_PARTICLES = new Set(['은', '는', '이', '가', '을', '를', '에', '에서', '로', '으로', '와', '과', '의', '도', '만']);

function normalizeText(value: string): string {
  return value
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[’‘`]/g, "'")
    .replace(/[_\\/\-.:;,()[\]{}<>|+=!?@#$%^&*~"]+/g, ' ')
    .replace(/[^a-z0-9+#\s가-힣]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function stemToken(token: string): string {
  if (token.length <= 3) return token;
  if (token.endsWith('ies') && token.length > 4) return token.slice(0, -3) + 'y';
  if (token.endsWith('sses') && token.length > 5) return token.slice(0, -2);
  if (token.endsWith('s') && !token.endsWith('ss') && token.length > 4) return token.slice(0, -1);
  return token;
}

interface QueryLexicon {
  tokens: Set<string>;
  ordered: string[];
}

function lexQuery(normalized: string): QueryLexicon {
  const ordered = normalized.split(' ').filter(Boolean).map(stemToken);
  return { tokens: new Set(ordered), ordered };
}

function termWindowSpan(ordered: readonly string[], terms: readonly string[]): number {
  const needed = new Set(terms);
  if (needed.size === 0) return Number.POSITIVE_INFINITY;
  let best = Number.POSITIVE_INFINITY;
  for (let start = 0; start < ordered.length; start += 1) {
    const seen = new Set<string>();
    const stop = Math.min(ordered.length, start + 12);
    for (let end = start; end < stop; end += 1) {
      if (needed.has(ordered[end])) seen.add(ordered[end]);
      if (seen.size === needed.size) {
        best = Math.min(best, end - start + 1);
        break;
      }
    }
  }
  return best;
}

function containsPhrase(normalized: string, phrase: string): boolean {
  if (!normalized || !phrase) return false;
  return normalized === phrase
    || normalized.startsWith(phrase + ' ')
    || normalized.endsWith(' ' + phrase)
    || normalized.includes(' ' + phrase + ' ');
}

function scoreSignal(signal: EcosystemCapabilitySignal, normalized: string, lexicon: QueryLexicon): EcosystemSignalMatch | undefined {
  const phrase = normalizeText(signal.phrase);
  if (!phrase) return undefined;
  const parts = phrase.split(' ').filter(Boolean);
  const stemmedParts = parts.map(stemToken);
  const uniqueParts = [...new Set(stemmedParts)];

  if (uniqueParts.length === 1) {
    const term = uniqueParts[0];
    let matchedText = lexicon.tokens.has(term) ? parts[0] : undefined;
    if (!matchedText && /^[가-힣]+[a-z0-9]*$/.test(term)) {
      matchedText = lexicon.ordered.find((token) => token.startsWith(term) && KOREAN_PARTICLES.has(token.slice(term.length)));
    }
    if (!matchedText) return undefined;
    return { signal: signal.phrase, weight: signal.weight, matchedAs: 'term', matchedText };
  }

  if (containsPhrase(normalized, phrase)) {
    return { signal: signal.phrase, weight: signal.weight, matchedAs: 'exact-phrase', matchedText: phrase };
  }

  const hits = uniqueParts.filter((part) => lexicon.tokens.has(part));
  if (hits.length === uniqueParts.length) {
    const span = termWindowSpan(lexicon.ordered, uniqueParts);
    if (span <= Math.max(5, uniqueParts.length + 3)) {
      return { signal: signal.phrase, weight: round2(signal.weight * 0.78), matchedAs: 'all-terms', matchedText: hits.join(' ') };
    }
    return undefined;
  }

  if (uniqueParts.length >= 3 && hits.length / uniqueParts.length >= 0.65) {
    const span = termWindowSpan(lexicon.ordered, hits);
    if (span <= Math.max(5, hits.length + 3)) {
      return { signal: signal.phrase, weight: round2(signal.weight * 0.34), matchedAs: 'partial-terms', matchedText: hits.join(' ') };
    }
  }

  return undefined;
}

function round2(value: number): number {
  return Math.round(value * 100) / 100;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function textFromInput(input: string | EcosystemAdviceInput): string {
  if (typeof input === 'string') return input.trim();
  const parts = [input.query, input.text, input.goal, input.context, input.testCommand]
    .filter((part): part is string => typeof part === 'string' && part.trim().length > 0);
  return parts.join('\n').trim();
}

function kindHints(input: string | EcosystemAdviceInput): EcosystemQueryKind[] {
  if (typeof input === 'string' || !Array.isArray(input.kindHints)) return [];
  const out: EcosystemQueryKind[] = [];
  for (const raw of input.kindHints) {
    const normalized = normalizeText(String(raw)).replace(/\s+/g, '-') as EcosystemQueryKind;
    if (VALID_QUERY_KINDS.has(normalized) && !out.includes(normalized)) out.push(normalized);
  }
  return out;
}

function detectQueryKinds(normalized: string, lexicon: QueryLexicon, hints: readonly EcosystemQueryKind[]): EcosystemQueryKind[] {
  const scored = (Object.keys(QUERY_KIND_SIGNALS) as EcosystemQueryKind[])
    .map((kind) => {
      const score = QUERY_KIND_SIGNALS[kind].reduce((sum, signal) => sum + (scoreSignal(signal, normalized, lexicon)?.weight ?? 0), 0);
      return { kind, score: round2(score) };
    })
    .filter((row) => row.score >= 3)
    .sort((a, b) => b.score - a.score || a.kind.localeCompare(b.kind));
  const out = scored.map((row) => row.kind);
  for (const hint of hints) if (!out.includes(hint)) out.unshift(hint);
  return out.slice(0, 5);
}

function copyEntryPoints(capability: EcosystemCapability): EcosystemEntryPoint[] {
  return capability.entryPoints.map((item) => ({ ...item }));
}

function copyCapability(capability: EcosystemCapability): EcosystemCapability {
  return {
    ...capability,
    queryKinds: [...capability.queryKinds],
    entryPoints: copyEntryPoints(capability),
    reusePlan: [...capability.reusePlan],
    cautions: [...capability.cautions],
    signals: capability.signals.map((signal) => ({ ...signal, kinds: signal.kinds ? [...signal.kinds] : undefined })),
  };
}

function confidenceFromScore(score: number): number {
  if (score <= 0) return 0;
  return round2(clamp(1 - Math.exp(-score / 22), 0, 0.98));
}

function scoreCapability(
  capability: EcosystemCapability,
  normalized: string,
  lexicon: QueryLexicon,
  queryKinds: readonly EcosystemQueryKind[],
): EcosystemCapabilityRecommendation | undefined {
  const deduped = new Map<string, EcosystemSignalMatch>();
  for (const signal of capability.signals) {
    const match = scoreSignal(signal, normalized, lexicon);
    if (!match) continue;
    const key = normalizeText(signal.phrase).split(' ').filter(Boolean).map(stemToken).join(' ');
    const previous = deduped.get(key);
    if (!previous || match.weight > previous.weight) deduped.set(key, match);
  }
  const matchDetails = [...deduped.values()]
    .sort((a, b) => b.weight - a.weight || a.signal.localeCompare(b.signal));
  if (matchDetails.length === 0) return undefined;

  const matchedWeight = matchDetails.reduce((sum, match) => sum + match.weight, 0);
  const kindAffinity = capability.queryKinds.filter((kind) => queryKinds.includes(kind));
  const affinityBoost = Math.min(4, kindAffinity.length * 1.5);
  const score = round2(matchedWeight + affinityBoost);
  const confidence = confidenceFromScore(score);
  const matchedTerms = [...new Set(matchDetails.map((match) => match.signal))];
  const reasons = matchDetails.slice(0, 5).map((match) => `matched "${match.signal}" by ${match.matchedAs}`);
  if (kindAffinity.length > 0) reasons.push(`query kind alignment: ${kindAffinity.join(', ')}`);
  reasons.push(`reuse target: ${capability.reuseInsteadOf}`);

  return {
    capabilityId: capability.id,
    name: capability.name,
    kind: capability.kind,
    confidence,
    score,
    matchedTerms,
    matchDetails,
    kindAffinity,
    reasons,
    firstStep: capability.entryPoints[0]?.usage ?? capability.reusePlan[0] ?? 'Inspect the owning capability before implementation.',
    reusePlan: [...capability.reusePlan],
    entryPoints: copyEntryPoints(capability),
    cautions: [...capability.cautions],
    capability: copyCapability(capability),
  };
}

function actionOriented(tokens: Set<string>): boolean {
  for (const token of ACTION_TOKENS) if (tokens.has(token)) return true;
  return false;
}

function optionNumber(value: number | undefined, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

export class EcosystemToolAdvisor {
  constructor(private readonly catalog: readonly EcosystemCapability[] = ECOSYSTEM_CAPABILITIES) {}

  advise(input: string | EcosystemAdviceInput, options: EcosystemAdviceOptions = {}): EcosystemAdvice {
    const query = textFromInput(input);
    const normalizedQuery = normalizeText(query);
    const lexicon = lexQuery(normalizedQuery);
    const tokens = lexicon.tokens;
    const queryKinds = detectQueryKinds(normalizedQuery, lexicon, kindHints(input));
    const filter = new Set((options.capabilityFilter ?? []).map((id) => String(id)));
    const catalog = filter.size > 0 ? this.catalog.filter((capability) => filter.has(capability.id)) : this.catalog;
    const maxResults = clamp(Math.trunc(optionNumber(options.maxResults, 5)), 1, 20);
    const minConfidence = clamp(optionNumber(options.minConfidence, 0.22), 0, 1);

    const ranked = catalog
      .map((capability) => scoreCapability(capability, normalizedQuery, lexicon, queryKinds))
      .filter((recommendation): recommendation is EcosystemCapabilityRecommendation => Boolean(recommendation))
      .sort((a, b) => b.score - a.score || b.confidence - a.confidence || a.capabilityId.localeCompare(b.capabilityId));

    let recommendations = ranked.filter((recommendation) => recommendation.confidence >= minConfidence).slice(0, maxResults);
    if (recommendations.length === 0 && options.includeLowConfidence === true) {
      recommendations = ranked.slice(0, maxResults);
    }

    const primaryRecommendation = recommendations[0];
    const reuseRecommended = Boolean(primaryRecommendation && primaryRecommendation.confidence >= Math.max(0.22, minConfidence));
    const action = actionOriented(tokens);
    const reinventingRisk: EcosystemAdvice['reinventingRisk'] = !primaryRecommendation
      ? 'low'
      : action && primaryRecommendation.confidence >= 0.5
        ? 'high'
        : (action && primaryRecommendation.confidence >= 0.3) || primaryRecommendation.confidence >= 0.55
          ? 'medium'
          : 'low';

    const falseRefusalGuard: FalseRefusalGuard = reuseRecommended && primaryRecommendation
      ? {
          shouldRefuse: false,
          avoidFalseRefusal: true,
          rationale: 'A concrete in-scope ecosystem capability matches the request, so a blanket inability/refusal or greenfield rewrite is not evidence-based.',
          suggestedResponse: `Reuse ${primaryRecommendation.name}: ${primaryRecommendation.firstStep}`,
        }
      : {
          shouldRefuse: false,
          avoidFalseRefusal: false,
          rationale: 'No strong catalog match was found; the correct response is narrower evidence gathering or clarification, not invention or a blanket refusal.',
          suggestedResponse: 'No reusable ecosystem capability is strongly evidenced yet; narrow the technical objective, then re-run capability matching before implementing.',
        };

    const unmatchedNeeds: string[] = [];
    if (!query) unmatchedNeeds.push('empty query');
    else if (queryKinds.length === 0) unmatchedNeeds.push('query intent was not classified as technical, API, automation, retrieval, orchestration, observability, or security');
    if (recommendations.length === 0 && query) {
      unmatchedNeeds.push('no ecosystem capability reached the confidence threshold');
    }

    const summary = primaryRecommendation
      ? `Reuse ${primaryRecommendation.name} (confidence ${primaryRecommendation.confidence}); avoid ${primaryRecommendation.capability.reuseInsteadOf}.`
      : 'No reusable ecosystem capability matched strongly; gather a narrower technical objective before implementation.';

    return {
      query,
      normalizedQuery,
      queryKinds,
      reuseRecommended,
      reinventingRisk,
      recommendations,
      primaryRecommendation,
      falseRefusalGuard,
      unmatchedNeeds,
      summary,
    };
  }

  analyze(input: string | EcosystemAdviceInput, options: EcosystemAdviceOptions = {}): EcosystemAdvice {
    return this.advise(input, options);
  }

  recommend(input: string | EcosystemAdviceInput, options: EcosystemAdviceOptions = {}): EcosystemCapabilityRecommendation[] {
    return this.advise(input, options).recommendations;
  }

  match(input: string | EcosystemAdviceInput, options: EcosystemAdviceOptions = {}): EcosystemCapabilityRecommendation[] {
    return this.recommend(input, options);
  }
}

export const EcosystemToolAdvisorService = EcosystemToolAdvisor;
export const EcosystemAdvisor = EcosystemToolAdvisor;

export function getEcosystemCapabilityCatalog(): EcosystemCapability[] {
  return ECOSYSTEM_CAPABILITIES.map(copyCapability);
}

export function createEcosystemToolAdvisor(catalog: readonly EcosystemCapability[] = ECOSYSTEM_CAPABILITIES): EcosystemToolAdvisor {
  return new EcosystemToolAdvisor(catalog);
}

export function adviseEcosystemTools(input: string | EcosystemAdviceInput, options: EcosystemAdviceOptions = {}): EcosystemAdvice {
  return new EcosystemToolAdvisor().advise(input, options);
}

export function analyzeEcosystemQuery(input: string | EcosystemAdviceInput, options: EcosystemAdviceOptions = {}): EcosystemAdvice {
  return adviseEcosystemTools(input, options);
}

export function matchEcosystemCapabilities(
  input: string | EcosystemAdviceInput,
  options: EcosystemAdviceOptions = {},
): EcosystemCapabilityRecommendation[] {
  return new EcosystemToolAdvisor().match(input, options);
}

export default EcosystemToolAdvisor;
