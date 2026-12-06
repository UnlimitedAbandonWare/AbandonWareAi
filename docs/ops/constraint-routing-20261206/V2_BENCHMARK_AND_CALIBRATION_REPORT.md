# V2 Calibration (M1–M6) & Adaptive Cascade (C7–C13) JVM Benchmark Report

- **Campaign ID**: `agy-constraint-routing-v2-20261206` (Successor to `agy-constraint-routing-20261206`)
- **Execution Engine**: Real Java 17 JVM (`AdaptiveCascadeRoutingEngine` + `AdaptiveRoutingV2IntegrationTest`, zero Python mock divergence per §11)
- **JVM Receipts**:
  - `var/constraint-routing-eval-v2/java_calibration_6methods_metrics.json`
  - `var/constraint-routing-eval-v2/java_c7_to_c13_comparison.json`
  - `data/agent-handoff/agy-campaigns/agy-constraint-routing-v2-20261206/postimages_and_junit_v2_receipt.json` (`14` suites, `238/238` PASS, `0` `--init-script` exclusions)

---

## 1. Probability Calibration & Cascade Comparison (`M1`–`M6`, §5)

Fit split: `N_cal = 90` calibration queries (`270` `(query, model)` JVM observations across `FAST`, `BALANCED`, `STRONG`).
Evaluation split: `N_hold = 30` unseen holdout queries with mid-flight ambiguity challenges on complex/volatile items.

| Method | Brier Score ($\downarrow$) | Equal-Width ECE-10 ($\downarrow$) | Equal-Mass ECE-10 ($\downarrow$) | Selection Error ($\downarrow$) | Empirical Success ($\uparrow$) | Oracle Regret ($\downarrow$) | Unnecessary Strong ($\downarrow$) | False-Light Rate ($\downarrow$) | Avg Norm. Cost | Adoption Verdict |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `M1_RAW_WEIGHTED` | `0.3068` | `0.2789` | `0.3456` | `36.67%` | `63.33%` | `0.3520` | `75.00%` | `22.73%` | `0.0456` | **REJECT** (Uncalibrated overconfidence; collinear static features) |
| `M2_GLOBAL_PLATT` | `0.2363` | `0.0764` | `0.3067` | `36.67%` | `63.33%` | `0.3520` | `75.00%` | `22.73%` | `0.0456` | **BASELINE ONLY** (Global monotone map cannot re-rank candidates or separate category difficulty) |
| `M3_HIERARCHICAL_BAYES_CATEGORY_PLATT` | `0.2306` | `0.1106` | **`0.1737`** | `36.67%` | `63.33%` | `0.3520` | `75.00%` | `22.73%` | `0.0456` | **ADOPT AS PROBABILITY LAYER** (`-43.4%` Equal-Mass ECE reduction via $\tau^2=6.0$ partial pooling on small $n_c \in \{5..11\}$) |
| `M4_UNCERTAINTY_ABSTENTION_ESCALATE` | **`0.0852`** | `0.2887` | `0.2887` | **`0.00%`** | **`100.00%`** | **`0.0386`** | `73.08%` | **`0.00%`** | `0.0989` | **CONDITIONAL HIGH-RISK ONLY** (`0%` false-light, but `2.17x` cost & `73.08%` over-promotion if used globally) |
| `M5_REACTIVE_STEP_CASCADE` | `0.1660` | `0.1240` | `0.2090` | `23.33%` | `76.67%` | `0.2525` | **`0.00%`** | `23.33%` | `0.0795` | **REJECT STANDALONE** (Blind `FAST` start incurs double latency/cost on hard queries and misses silent reasoning errors) |
| **`M6_UNIFIED_CASCADE_ROUTING`** | **`0.1949`** | **`0.0977`** | **`0.2006`** | **`26.67%`** | **`73.33%`** | **`0.2623`** | **`54.55%`** | **`10.53%`** | **`0.0559`** | **ADOPT DEFAULT ENGINE** (ETH Zurich `arXiv:2410.10347` Bellman expected utility over `M3`; cuts False-Light `-53.7%` at `-43.5%` lower cost than `M4`) |

### Finite-Sample Proof Why Unpooled Isotonic Regression Was Excluded (§5)
- With `N_cal = 90` partitioned across `10` categories (`5..11` queries per category), worst-case Bernoulli standard error is $\sqrt{0.25 / n_c} = 15.1\%\text{–}22.4\%\text{p}$. Per `scikit-learn` `CalibratedClassifierCV` guidance (`N << 1000`), non-parametric isotonic regression memorizes step-function noise. Hierarchical L2-regularized Platt (`M3`, $\lambda=0.02, \tau^2=6.0$) shrinks sparse categories smoothly toward the global slope while cutting Equal-Mass ECE from `0.3067` to `0.1737`.

---

## 2. Candidate Architecture Comparison (`C7`–`C13`, §19)

Evaluated in real Java (`AdaptiveRoutingV2IntegrationTest`) across the 20-case V2 Hard Challenge Suite (`V2-CH-01..20`) spanning multi-repair Korean utterances, quoted/negated format traps, downstream `VerbosityDetector` shadowing, flag-only GraphRAG false-completion, `DRIFT` retrieval insufficiency, and mid-flight cascade recovery:

| Candidate | Scope | Passed / 20 | Pass Rate | DRIFT Recoveries | Cascade Escalations | Avg Norm. Cost | Architectural Verdict |
|---|---|---:|---:|---:|---:|---:|---|
| `C7_V1_BASELINE` | V1 single-shot constraint routing + `M2` | `3 / 20` | `15.0%` | `0` | `0` | `0.0464` | Vulnerable to downstream `VerbosityDetector` shadowing, Korean inline multi-repair traps, and mid-flight evidence gaps |
| `C8_LIFECYCLE_PROPAGATION` | `C7` + 7-state `ConstraintLifecycleTracker` + downstream shadowing elimination | `8 / 20` | `40.0%` | `0` | `0` | `0.0464` | Eliminates `VerbosityDetector` overwrite & flag-only GraphRAG false completion (`+25%p`) |
| `C9_EMPIRICAL_BAYES_CALIBRATED` | `C7` + `M3` Empirical-Bayes category Platt | `3 / 20` | `15.0%` | `0` | `0` | `0.0464` | Essential probability foundation (`Equal-Mass ECE = 0.1737`), insufficient without `C8/C10/C11/C12` |
| `C10_MIDFLIGHT_CASCADE_REEVAL` | `C7` + `M5` reactive mid-flight escalation | `5 / 20` | `25.0%` | `0` | `20` | `0.0793` | Over-escalates (`20/20` reactive promotions, `+70.9%` cost) when lacking initial `M6` unified routing |
| `C11_KOREAN_MULTITURN_DISCOURSE` | `C7` + `KoreanDiscourseRepairAnalyzer` + multi-turn constraint decay | `9 / 20` | `45.0%` | `0` | `0` | `0.0464` | Solves ASR/filler/quoted/negated/substring (`범위에서` vs `위에서`) traps & stale prohibition decay (`+30%p`) |
| `C12_GRAPHRAG_DRIFT_SUFFICIENCY` | `C7` + `AdaptiveGraphRagSufficiencyGate` (`Basic`/`Local`/`Global`/`DRIFT` + versioned cache) | `7 / 20` | `35.0%` | `4` | `0` | `0.0464` | Recovers all `4` evidence-gap queries via bounded `DRIFT` follow-up while preserving dated contradictions |
| **`C13_UNIFIED_ADAPTIVE_V2`** | **Integrated `C8 + C9 + M6 + C11 + C12`** | **`20 / 20`** | **`100.0%`** | **`4`** | **`4`** | **`0.0670`** | **SELECTED PRODUCTION V2 ARCHITECTURE (`100%` pass rate, `80%` fewer escalations & `-15.5%` lower cost than `C10`)** |
