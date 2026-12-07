### 1. finding

task_received=SELFASK-TRIAD-C6308ED5

**Keep the durable product USD reservation in the Java Jev dispatch path.** Reusing the developer-tool Python gate for product admission would let two requests pass against the same remaining balance. The gate reads historical spend and returns permission without creating a hold. Java’s current quota counts dispatches in memory and resets on restart.

For a minimal diff, give `JevEvaluationRuntime` one transactional reservation path shared by verdict, structured choice, and connectivity recheck. Commit the hold before transport and settle it against reported cost by reservation ID. Retain the hold when billing is unknown and release it when dispatch was prevented. A refusal can use the existing `budget_skip` path.

### 2. evidence

- **Product observation.** `dailyCalls` is a process-local UTC counter. The structured-choice path reserves one call, invokes transport, then logs optional `billedUsd` on completion. The verdict and recheck paths also reserve calls. `main/java/com/example/lms/assist/JevEvaluationRuntime.java:31`, `:140`, `:209`, `:286`, `:369`, `:383`, `:395`.
- **Developer-tool observation.** The KST ledger records real sends. `gate()` compares the recorded total with the period cap, while `append()` has a separate lock. `reservedUsd` is a fallback estimate for a recorded send whose cost is unknown. `scripts/apikit/jev_ledger.py:5`, `:106`, `:166`, `:176`, `:220`, `:243`.
- **Provenance.** Task `homepage-synergy-jev-selfask-20261207`, challenger axis, scoped to the Java dispatch and Python ledger boundary. Owner, session, message, external run, and source ID are unknown. Working-tree source inspected and tested on **2026-12-07 at 12:26 KST**. Java SHA-256 `e074856b1485cf78c17b0374298d80bdfdc7bf3309bc2eea5c8dceed1a52209c`.

### 3. uncertainty

The counterexample uses two synthetic sessions and one unchanged ledger snapshot with **$0.0002** remaining. Both gate calls admit. At **$0.0002** per send, the modeled total rises from **$0.4998** to **$0.5002** against a **$0.50** cap. Actual billing, Java restart behavior, OpenAI entitlement classification, Self-Ask axis selection, and alert delivery were `NOT_RUN`. The requested `context-handoff.md` was unavailable at the specified path and was not found in the bounded skill search.

### 4. recommended next check

**Single falsifier:** present two admissions with enough budget for one. A hard reservation gate must admit exactly one. The following read-only PowerShell probe ran the current Python gate twice before either synthetic sender could record a result. It used an in-memory ledger snapshot and made no HTTP calls.

```powershell
@'
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import runpy

p = Path("scripts/apikit/jev_ledger.py")
ns = runpy.run_path(str(p))
now = ns["PERIOD_END_KST"] - timedelta(seconds=1)
gate = ns["gate"]
cap, unit = (Decimal(str(ns[k])) for k in ("PERIOD_CAP_USD", "RESERVED_USD"))
spent = cap - unit
gate.__globals__["iter_entries"] = lambda path=None: [
    {"dayKst": ns["day_kst"](now), "httpStatus": 200, "costUsd": float(spent)}
]
decisions = [gate(ns["GATEWAY_HOST"], {"AWX_AGENT_SESSION": s}, now)
             for s in ("synthetic-A", "synthetic-B")]
print(sha256(p.read_bytes()).hexdigest(), decisions, spent + decisions.count(None) * unit)
'@ | python -B -
```

**Result:** The cap invariant failed. Both decisions were `None` (admit), yielding a modeled total of `$0.5002`. Tested Python SHA-256 `2b2c65c8a3e5c6f016d204afdf09c50c8efec2803a950735fd88872fcfd29b78`.

stance: OPPOSE  
evidence_tier: T1
