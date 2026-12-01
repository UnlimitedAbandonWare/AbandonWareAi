# Session failure collection and measured prescriptions

Entry: `python -B scripts/selfimprove/run.py all`.
Contract and commands: `scripts/selfimprove/README.md`.

- Read recent structured tool failures; never export user messages, raw queries,
  environment values, credentials, cookies or authentication state.
- Catalog counts signatures with original source line references. A signature
  is not root-cause proof. Unknown types remain UNCLASSIFIED; use zero LLM calls
  by default and never promote an opaque GLM response into review evidence.
- Prescriptions need causal reproduction and current ownership before source
  edits. Existing journal/lease/checkpoint tools govern those edits. Keep foreign
  live leases reserved and queue only the affected paths.
- PASS requires current, bound execution evidence. Text claims, unbound zero
  exits, DEFERRED and missing verification are not PASS. Preserve contradictions.
- After three distinct later sessions, ineffective or newly failing advisory
  prescriptions may be disabled with a backup. Never auto-revert product source,
  authentication, protection, GPU/system settings or another writer's changes.
- Full analysis/empty/failed exit codes are 0/2/1 respectively. Check artifact
  verdicts before claiming a repair, browser, provider, or product success.
- Stop uses a supported JSON adapter with analysis status preserved in
  `var/selfimprove/hook.json`; transport exit 0 is not analysis PASS.

Official specification checks, 2026-10-11: Python 3.11 stream encoding contract
([sys](https://docs.python.org/3.11/library/sys.html),
[TextIOWrapper.reconfigure](https://docs.python.org/3.11/library/io.html#io.TextIOWrapper.reconfigure));
Playwright isolated authentication/state handling
([authentication](https://playwright.dev/docs/auth)). Spring Security's current
logout/CSRF documentation was auxiliary context only; version-specific 6.3 URLs
were unavailable, so no security code was imported. Local build remains Java 17,
Spring Boot 3.3.4 and LangChain4j 1.0.1.
Codex Stop JSON/exit semantics were checked against the current official
[hooks reference](https://developers.openai.com/codex/hooks/) on 2026-10-11;
only the existing command/commandWindows shape and supported systemMessage
field are used, with no continuation decision.
