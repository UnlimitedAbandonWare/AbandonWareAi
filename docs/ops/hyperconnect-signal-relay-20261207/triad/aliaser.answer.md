# 1. finding
task_received=SELFASK-TRIAD-44D03D27
Direct cross-product wiring faces seven real failure boundaries—restricted `AGENTS` allowlists, strict `PRIVATE` free-text filters, unapplied Telegram-Git push assumptions, local-vs-remote commit divergence, and foreign write claims—requiring strict scope shrinkage and fallback routing rather than direct in-place mutation of shared buses.

# 2. evidence
- `scripts/orchestra_git_memory.py:17` restricts `AGENTS = ("codex", "gptpro")` and `scripts/orchestra_git_memory.py:23` (`PRIVATE`) rejects Windows paths, `session_id=`/`run_id=` tokens, and `data/`/`var/` files (`scripts/orchestra_git_memory.py:121`).
- `scripts/orchestra_signal.py:42` omits `"dot"` from `AGENTS`, and `scripts/grok_telegram_absorb.py:32` (`portable_handoff`) sets `authority_transferred: False` with no Telegram-triggered Git push active.
- `scripts/git_shared_context.py:47` publishes `LATEST.md` and `CHECKPOINT.json` only from remote `origin` commits inside GitHub Actions (`scripts/git_shared_context.py:701`), leaving unpushed local HEAD commits invisible to GPT Pro Web.
- `scripts/agy_dot_relay.py:42` isolates `antigravity_desktop` <-> `chatgpt_dot` from `local_codex_dot` (`memsync.py`), and `scripts/agy_dot_relay.py:407` filters `e.get("currency") == "current"` while `scripts/grokbot_memory_primer.py:512` emits `"scopeState"`.

# 3. uncertainty
- Because `origin/codex/owned-runtime-browser-restart` (`516adecb5c1880ffadab299c5059823e3bc27992`) and local `HEAD` (`7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`) have diverged histories, GitHub blob URLs are valid only when blob/commit reachability on `origin` is verified.

# 4. recommended next check
Verify that `scripts/awx_hyperconnect_relay.py` never touches foreign-claimed files (`agent_signal_bus.py`, `agy_dot_relay.py`, `memsync.py`, `orchestra_signal.py`), checks `origin` commit/blob reachability before emitting GitHub links, and preserves Codex+DOT fallback cards when direct connection is unavailable.

stance: SUPPORT
evidence_tier: T1
