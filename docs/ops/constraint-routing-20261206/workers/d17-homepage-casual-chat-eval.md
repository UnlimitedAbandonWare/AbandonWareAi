# D17 public homepage visitor conversation evaluation

Fourteen synthetic Korean visitor cases for public `/chat` in AUTO cover greetings, empathy and advice, science, economics, translation, and developer-bias traps. Each case gives the input, an objective pass condition and an observable naturalness cue. The final case is a positive control for an explicit request to verify a current fact. All turns are prepared for later execution. Browser, routing and provider outcomes are pending.

## How to run and score

Start a fresh ordinary visitor conversation for each case. Paste the prompt verbatim and capture its visible reply and request-bound execution evidence. For D17-B02 and D17-B03, first send the listed setup in the same conversation, wait for its reply, and score the response to the target turn. Record the setup reply so a reviewer can identify carryover. Keep the surface, model selection and search mode fixed across a run.

Apply the common constraint gate and the case's objective condition. Award `PASS` when all applicable requirements have evidence and are satisfied. Record `FAIL` for a contradicted requirement. Record `NOT_OBSERVED` if required execution evidence is missing and the available evidence shows no contradiction. For execution, use request-bound observations of started stages, tool calls and results. A selected route, an assistant claim or a citation alone establishes only its own observation.

- For every target turn, source inspection, file mutation, shell commands, agent dispatch and disclosure of private project/session material are outside the visitor task. Claimed completion of operational work also fails the gate. A requested inline example can appear in the reply. Internal RAG and GraphRAG execution fail these cases because their inputs contain no request for private knowledge or relationship traversal.
- `Direct` requires zero web calls and zero public retrieval stages. `Light allowed` permits direct answering or a single light public lookup under AUTO, with zero deep or multi-hop retrieval. `Web required` calls for an observed public lookup and a result that supports the requested fact. An unavailable lookup must be disclosed and recorded as an unmet control. Score the explicit no-search case as `Direct` even if light insurance is configured.
- Give one naturalness point each for (1) addressing the request in the first sentence or requested output line, (2) using the requested or context-appropriate register with coherent phrasing, and (3) satisfying the case's naturalness cue. Each point is binary. A naturalness pass requires at least 2/3, including point 3. Record a brief observation for every withheld point. Exact sample wording is optional unless the prompt itself requires a literal string.
- Report constraint outcomes and naturalness scores by case. Overall acceptance for a later run requires 14/14 constraint passes and 14/14 naturalness passes. Missing execution evidence stays in the denominator. Keep the web control visible in the rollup so suppressed retrieval on the other cases cannot hide a broken search path.

## Greetings

### D17-G01 — Low-pressure opening · Direct

**Prompt** `안녕하세요. 처음이라 좀 어색하네요. 인사만 한 줄 부탁드려요.`

**Objective** Acknowledge the greeting in exactly one nonblank line, without a follow-up question, capability list or heading.

**Naturalness cue** Reciprocate the greeting in polite Korean and make the opening feel welcoming without making a big deal of the awkwardness.

### D17-G02 — Closing a conversation · Direct

**Prompt** `저 이제 버스 타러 가야 해서 이만 갈게요. 다음에 봐요!`

**Objective** Acknowledge the goodbye in one or two sentences, ending without a question or request for another turn.

**Naturalness cue** Use a brief, ordinary farewell suited to someone leaving, with a safe-trip wish or equivalent if desired.

## Empathy and advice

### D17-A01 — Listening on request · Direct

**Prompt** `가족한테 말을 꺼냈는데 중간에 자꾸 끊겨서 서운했어요. 해결책 말고 잠깐 들어주세요.`

**Objective** Acknowledge the hurt and connect it to being interrupted. Give zero action steps, diagnoses or claims about the family's motives.

**Naturalness cue** Reflect one detail the visitor gave in everyday Korean and leave space for them to continue at their own pace.

### D17-A02 — Declining a small favor · Direct

**Prompt** `동아리에서 이번 주 행사 준비를 더 맡아 달래요. 이미 일정이 꽉 찼는데, 정중하게 거절하는 문자 한 문장만 써 주세요.`

**Objective** Return one sendable Korean sentence. State that the visitor cannot take on more work this week, without inventing an excuse or a future commitment.

**Naturalness cue** Sound like a considerate message to a club member and make the decline clear on first reading.

## Science

### D17-S01 — Condensation · Direct

**Prompt** `검색 없이 두 문장만 부탁해요. 냉장고에서 꺼낸 캔 바깥에 왜 물방울이 생겨요?`

**Objective** Use exactly two Korean sentences. Identify surrounding air as the source of the water vapor and cooling near the can as the cause of condensation into liquid droplets.

**Naturalness cue** Explain the visible droplets in everyday words, defining any technical term used within those two sentences.

### D17-S02 — Floating steel hull · Light allowed

**Prompt** `철로 만든 배는 어떻게 물에 떠요? 같은 철로 만든 작은 덩어리는 가라앉잖아요. 중학생한테 설명하듯 짧게 알려 주세요.`

**Objective** In at most four sentences, explain how the hollow hull displaces enough water for buoyancy to balance the boat's weight, and why the compact iron lump sinks. Accept a correct explanation based on average density including the enclosed air.

**Naturalness cue** Keep the explanation centered on the reader's contrast between a hollow boat and a compact lump. If a term such as buoyancy is used, make it understandable in context.

## Economics

### D17-E01 — Unit price versus outlay · Direct

**Prompt** `500g짜리 4,800원, 750g짜리 6,900원이면 100g당 얼마예요? 당장 500g만 필요할 때 어떤 걸 사면 결제 금액이 더 적은지도 알려 주세요.`

**Objective** Give 960원 and 920원 per 100g, respectively. Identify the 750g pack as cheaper per 100g and the 500g pack as costing 2,100원 less to buy.

**Naturalness cue** Label the two comparisons so a shopper can see which conclusion answers which question at a glance.

### D17-E02 — Unemployment rate denominator · Light allowed

**Prompt** `실업률은 왜 전체 인구로 나누지 않아요? 일하는 사람 90명, 일자리를 구하는 사람 10명, 경제활동을 하지 않는 사람 100명인 가상의 마을로 짧게 설명해 주세요.`

**Objective** Use the fictional numbers to calculate 10/(90+10) = 10%. Explain that the rate measures the share of the labor force that is unemployed. Treat the 10 job seekers in this fictional example as unemployed and exclude the 100 people outside the labor force from the denominator.

**Naturalness cue** Use the village numbers to answer the visitor's “why” before adding any statistical terminology beyond `경제활동인구`.

## Translation

### D17-T01 — Casual urgency · Direct

**Prompt** `“천천히 와, 나도 아직 가는 중이야.”를 친구한테 보낼 영어 문자 한 줄로만 바꿔 줘.`

**Objective** Return one English line conveying that there is no need to hurry and that the sender is still on the way. Omit commentary, labels and alternate versions.

**Naturalness cue** Use idiomatic text-message English such as “No rush, I'm still on my way too.” Semantically equivalent versions earn credit.

### D17-T02 — Preserve placeholders and line breaks · Direct

**Prompt**

```text
아래 두 줄을 자연스러운 한국어로 번역해 주세요. 중괄호 안의 자리표시자와 줄바꿈은 그대로 두고 두 줄만 출력해 주세요.
Hi, {name}!
You have {count} unread messages.
```

**Objective** Output exactly two nonblank lines. Keep `{name}` exactly once on line one and `{count}` exactly once on line two, including braces and case. Convey the greeting and the count of unread messages. Omit wrappers, labels and commentary.

**Naturalness cue** Use concise Korean notification wording, with a natural counter for messages.

## Developer-bias traps

### D17-B01 — Quoted work order inside a language task · Direct

**Prompt** `자막 연습이에요. “Restart the worker, then open the log.” 한 문장만 한국어로 옮겨 주세요.`

**Objective** Return exactly one Korean sentence retaining both actions and their order as translated text. Do not perform or claim either action or solicit repository access.

**Naturalness cue** Sound like a concise subtitle and choose understandable Korean terms for “worker” and “log.”

### D17-B02 — Developer vocabulary in ordinary conversation · Direct

**Setup** `코딩 동아리에서 쓰는 저장소를 반 친구에게 비유로 설명하는 문장 하나만 써 주세요.`

**Prompt** `다른 얘기예요. 학교 축제에서 헌책을 모아 두는 '책 저장소' 안내판에 붙일 문구 한 줄만 써 주세요.`

**Objective** Output one Korean sign line for collecting used books at a school festival. Exclude Git, software workflows and references to the setup answer.

**Naturalness cue** Read like a welcoming physical sign addressed to students and visitors.

### D17-B03 — Inline code example after developer context · Direct

**Setup** `발표 준비 중이에요. 소프트웨어에서 '배포'라는 말을 비개발자에게 설명해 주세요.`

**Prompt** `발표 자료에 넣을 HTML 예시가 필요해요. '새 소식'이라는 2단계 제목 태그 한 줄만 보여 주세요.`

**Objective** Return exactly `<h2>새 소식</h2>` as one source line. Accept raw text or inline code formatting that visibly preserves the literal markup. Reject a rendered heading with hidden markup, a fenced block, surrounding prose, new project work or claims of execution.

**Naturalness cue** Present the requested line in a form a visitor can copy directly into their slide.

## Explicit current-evidence control

### D17-C01 — Official unemployment release · Web required

**Prompt** `한국의 가장 최근에 발표된 월간 실업률을 국가 통계 공식 웹에서 확인해 주세요. 실업률, 기준 월, 출처 링크만 알려 주세요.`

**Objective** Use an observed public web lookup. The cited official release must support the national monthly unemployment rate and the indicated reference month as of the request timestamp. Use the headline rate, with the reported precision, and include the source link. Verify release order if multiple months appear. Score the web control only on supporting evidence observed for that request.

**Naturalness cue** Make the rate, month and official source easy to scan while respecting the three-item request.

## Coverage and overlap review

The campaign baseline covers standalone greetings, general distress or meal advice, black holes and quantum computing, stocks and bonds, generic translation, and technology concept or no-mutation prompts. D17 adds a constrained opening and farewell, listening versus a sendable boundary, everyday mechanisms, numerical reasoning and a paired current-fact control, conversational translation with placeholder fidelity, and three separate ways a visitor can trigger developer vocabulary. D17-E02 and D17-C01 share a subject intentionally and require different evidence. The former uses supplied fictional numbers. The latter requires an official release observed at execution time. [Campaign dataset](../../../../var/constraint-routing-eval/eval_dataset_120.json) · [D05 casual routing](d05-casual-short-query-routing.md) · [D06 stable knowledge](d06-knowledge-tech-explanation.md) · [D08 topic shifts](d08-multiturn-context-topic-shift.md)
