# Answer quality gate

Uses the existing local `/api/chat/sync`, distinct from ranking metrics in
`tools/rag-eval`. It adds no provider client, retriever, model route, or security
configuration. The 120 rows are a **public/synthetic seed**, distributed 40
fact/web, 40 internal-document, 20 relationship, and 20 interview cases. The
internal-document rows use the existing synthetic `A_project_codename.md`
fixture; ingestion into the current index must be established independently.
Paraphrases share facts and are not 120 independent production judgments.

```powershell
python -B scripts/test_model_policy.py resolve --purpose quality
python -B tools/quality-gate/run_gate.py --baseline --model <catalog-id> --judge-model <fixed-quality-id> --out data/agent-handoff/<run>/baseline
python -B tools/quality-gate/run_gate.py --compare data/agent-handoff/<run>/baseline/results.json --model <same-id> --judge-model <same-quality-id> --out data/agent-handoff/<run>/after
```

Defaults: 120 questions, 600-second total ceiling, 45 seconds per request,
at most 120 answer + 240 judge POSTs and 240 owned trace GETs, and zero public
sends. A judge JSON syntax/schema parse failure permits one additional judge
POST for that row within the same time ceiling. Answers and trace GETs are
not retried; HTTP failures (including 401/403/429), generation failures, and
unproven trace/model identity stop the run. Redirects are not followed.
`--limit` supports a smaller experiment but does not prove the full 120-row
acceptance. A timeout or first HTTP/generation/model failure, or a second
judge parse failure, stops the
run, writes an incomplete report, and returns 1. Judge is optional for transport
measurements; an unjudged baseline returns 1 and never implies correctness.
Every output directory must be new. Missing/null measurements remain unknown.
Comparison requires identical gate-source/dataset/rubric/model/endpoint contracts and exact
row coverage. Any lower accuracy/evidence/HTTP success or >20% p95 increase
returns 1; incomplete or incompatible runs cannot claim no regression.

`RESULTS.md` and `results.json` record hashes, categorical receipts, observed
provider response counts, native grounding/regular evidence HTTPS URLs without
query strings, marker-only local citations, and timing.
They do not contain raw prompts, answers, traces, cookies, or authentication
state. Provider response counts cannot prove total internal HTTP attempts or
search-query billing; those require the server's existing usage ledger.
Each successful answer/judge must resolve its own turn through the existing
session-owned JSON trace endpoint with the same fresh in-memory cookie jar.
Positive session/turn/message IDs, exact turn matching, and explicit observed
model/provider are required. Missing, conflicting, or inaccessible receipts
stop the run; requested/selected model names cannot fill the gap. Reports save
only allowlisted diagnostics. `executionMode.httpAttempts` is a server aggregate,
not a per-provider or main/auxiliary billing count; `fallbackCount` is not an
attempt count. The fixed rubric hash and judge model are stored in each result. The judge
uses expected facts/source text from this seed; it does not fetch pages or
infer citation correctness merely from URL presence. Citation score is null
when actual source content is unavailable; a row with citations and no citation
judgment cannot pass the quality comparison. Do not replace this seed with
private prompts without a separately authorized data-handling contract.
All 40 web rows include a short official-source paraphrase, checked date, and
version/contract note. Each set of four paraphrases shares one verified fact.
The fixed judge sees both that content and its known source URLs. Citations
outside those known sources, including marker-only local references or URLs
excluded for query/fragment privacy, stay unknown and cannot produce a quality
pass. Missing web-source content fails before generation calls.
Judge output is parsed as strict JSON. Only `correct` and `citationCorrect`
can update a row; extra model/trace/citation fields are discarded. The current
runner records a format receipt for the accepted judgment only; a failed
first parse has no separate trace/format receipt. A second parse failure
leaves an incomplete run; prose or fenced JSON is not silently converted
into a valid judgment.
When the response has no citations, citation correctness is always null and
status is `NOT_APPLICABLE`, even if the judge supplies a boolean. Only actual
required citations with checked source content can enter citation accuracy.
Reports expose `citationRequiredCount`, `citationJudgedCount`, and
`citationCoverageRate` alongside that conditional accuracy. A comparison fails
with `citationCoverageLost` if any previously cited row loses its citation
requirement, even when conditional accuracy rises or a newly cited different
row keeps total coverage unchanged. Uncited rows still remain not applicable;
auxiliary citation coverage does not change main-response evidence counts.

```powershell
python -B -m unittest discover -s tools/quality-gate -p test_run_gate.py -v
node --test src/test/js/chat-rescue-failsoft.test.cjs
```

Checked 2026-10-11: Java 17, Spring Boot 3.3.4, LangChain4j 1.0.1. The local
BOM and existing resolved classpath receipts agree on Security 6.3.3 and
Reactor Core 3.6.10; loaded runtime jars were not inspected. Default logout
semantics were cross-checked against the official
[Security 6.3.3 implementation](https://raw.githubusercontent.com/spring-projects/spring-security/6.3.3/web/src/main/java/org/springframework/security/web/authentication/logout/SecurityContextLogoutHandler.java)
and [CSRF-aware logout matcher](https://raw.githubusercontent.com/spring-projects/spring-security/6.3.3/config/src/main/java/org/springframework/security/config/annotation/web/configurers/LogoutConfigurer.java).
Timeout cancellation/error behavior follows the official
[Reactor 3.6.10 implementation](https://raw.githubusercontent.com/reactor/reactor-core/v3.6.10/reactor-core/src/main/java/reactor/core/publisher/FluxTimeout.java).
The current native `generateContent` contract uses
[`groundingChunks.web.uri` and `groundingSupports`](https://ai.google.dev/gemini-api/docs/generate-content/google-search).
The newer Interactions API has a different response shape; it was not copied
into this implementation. Authentication isolation follows
[Playwright browser contexts](https://playwright.dev/docs/browser-contexts)
and [auth-state guidance](https://playwright.dev/docs/auth).

Gemini rescue remains an auxiliary publication, with its existing opt-in and
three-second timeout. It never enters the main model prompt or learning
memory. The main `/chat` now displays one plain failure/no-evidence notice for
known attempted failure receipts while preserving the main answer. Current
source defaults are OFF; the reference's claim of an ON default was not
verified, and this gate does not change user/session preferences or Display.
