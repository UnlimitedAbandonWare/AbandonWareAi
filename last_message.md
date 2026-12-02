# Chat Signature and Observatory integration

RESULT: PASS - Integrated local CSS, deferred FX and the Observatory link with scoped code contrast.

## Source evidence

| Path | Preimage SHA-256 | Postimage SHA-256 |
| --- | --- | --- |
| `main/resources/templates/chat-ui.html` | `9d18f9621e81b14ab4352806fdb9b4406059605bbac38ab1e4bd6a3272d83e7c` | `b34c1d4174e1900e451a6cfd832902f4450917bd6c03e623924d49608eaba368` |
| `main/resources/static/css/chat-signature-layer.css` | `b04ce47ab1fbf705965c3ed31d30fde11823254c1c8d657ea3ed751db0bea2b1` | `030d3edd0f85b6657bf733fe5480daa02274633a691b9b8fb7349777501fa4d3` |

- Removing the three new adjacent template lines reconstructs the preimage byte for byte. This verifies preservation of the existing Thymeleaf markup, IDs, test IDs and script order.
- Two CSS rules apply the dark surface and inherited text color to answer code blocks. Inline code outside `<pre>` keeps the shared stylesheet treatment.
- Calculated contrast on `#161b26` in both workspace themes is 15.34:1 for plain code, 9.90:1 for keywords, 11.46:1 for strings, 8.94:1 for comments, 11.62:1 for numbers and 11.50:1 for types.
- CSS external URL and trailing whitespace checks each returned zero hits. Added source matched zero credential patterns. The FX script and Observatory HTML matched their original SHA-256 hashes.

## Verification

| Command | Result | Elapsed | Started UTC |
| --- | --- | ---: | --- |
| `node --check main/resources/static/js/chat-signature-fx.js` | `exit 0` | 50 ms | 2026-11-28T05:51:29.2721088Z |
| `node src/test/js/chat-signature-layer.test.cjs` | `exit 0` | 71 ms | 2026-11-28T05:51:29.3286567Z |
| `node src/test/js/chat-lab-observatory.test.cjs` | `exit 0` | 124 ms | 2026-11-28T05:51:29.4012676Z |
| `node scripts/chat_ui_view_layer_contract_tests.js` | `exit 0` | 48 ms | 2026-11-28T05:51:29.5258227Z |
| `node scripts/chat_ui_stream_contract_tests.js` | `exit 0` | 556 ms | 2026-11-28T05:51:29.5743123Z |
| `python -B scripts/verify_chat_library_invariants.py --json` | `exit 0` | 197 ms | 2026-11-28T05:51:30.1311966Z |

The before-edit probe found all three anchors and the dark code surface absent. The byte comparison and color checks passed after the edit. Browser and live-server checks are `NOT_RUN` for this offline dispatch.

## Scope lease

- Task `chat-c4-integrate-20261128-980bf1b8`. Template and CSS checks, claim and preimage verification each returned `exit 0`.
- The template scope check reported two journal advisories and zero conflicting active leases.
- `agent_scope_lease.py done` returned `exit 0` in 1515 ms. Lease released: true. Journal closed: true.
