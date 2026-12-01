"""Tests for doc_tier_check.py (fixture tree, no repo writes)."""
import hashlib, json, os, shutil, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import doc_tier_check as dtc

REG = """version: 1
banner_prefix: "> DOC-TIER: T3"
facts:
  - id: MRBD_VIEWPORT_600
    tier: T0
    device: mrbd
    facet: geometry
    value: "600x600"
    anchors:
      - {path: main/resources/static/assets/display/meta/index.html, regex: 'width=600, height=600'}
code_knobs:
  java: main/java/LensDisplayPrefs.java
  receiver: main/resources/static/assets/display/meta/receiver.js
  app: main/resources/static/assets/display/app.js
  knob_doc: docs/volatile-knobs.md
  meta_index: main/resources/static/assets/display/meta/index.html
  ui_index: main/resources/static/assets/display/index.html
  nova_java: main/java/NovaFocusSettings.java
  card_prompt: main/java/ConversateCardPrompt.java
docs:
  - {pattern: "docs/research/EVEN-*", tier: T3, device: even-g2, facets: [behavior]}
  - {pattern: "docs/T1-*", tier: T1, device: mrbd, facets: all}
  - {pattern: "docs/meta-display-*", tier: T2, device: mrbd, facets: all}
  - {pattern: "docs/archive/*", tier: T4, device: any, facets: all}
  - {pattern: "*", tier: T2, device: any, facets: all}
range_claim_knobs:
  - {id: font, min: MIN_FONT, max: MAX_FONT, units: 'px', ms: false, zero_ok: false, phrases: '글자|폰트|글꼴|font|transcriptFontPx|hintFontPx'}
  - {id: transcriptLines, min: MIN_TRANSCRIPT_LINES, max: MAX_TRANSCRIPT_LINES, units: '줄|lines?', ms: false, zero_ok: false, phrases: '전사|자막|transcriptMaxLines|transcript|caption'}
  - {id: hintPageLines, min: MIN_HINT_PAGE_LINES, max: MAX_HINT_PAGE_LINES, units: '줄|lines?', ms: false, zero_ok: false, phrases: 'hintPageLines|hint[-\s]?page[-\s]?lines|hint-lines|힌트|hint'}
  - {id: hintTargetChars, min: MIN_TARGET_CHARS, max: MAX_TARGET_CHARS, units: '자|chars?', ms: false, zero_ok: false, phrases: 'hintTargetChars|hint-target-chars|target\s*chars|목표\s*글자|글자\s*수'}
  - {id: ttl, min: MIN_TTL_MS, max: MAX_TTL_MS, units: 'ms|s(?:ec(?:ond)?s?)?|초', ms: true, zero_ok: false, phrases: 'TTL|표시\s*시간|유지\s*시간|display[-\s]?hold|hold'}
  - {id: autoPage, min: MIN_AUTO_PAGE_MS, max: MAX_AUTO_PAGE_MS, units: 'ms|s(?:ec(?:ond)?s?)?|초', ms: true, zero_ok: true, phrases: 'autoPageMs|auto[-\s]?page|페이지\s*간격|자동\s*넘김|page[-\s]?interval'}
  - {id: triggerQuiet, min: MIN_TRIGGER_QUIET_MS, max: MAX_TRIGGER_QUIET_MS, units: 'ms|s(?:ec(?:ond)?s?)?|초', ms: true, zero_ok: false, phrases: 'triggerQuietMs|trigger[-\s]?quiet|조용\s*시간|quiet'}
  - {id: cueCooldown, min: MIN_CUE_COOLDOWN_MS, max: MAX_CUE_COOLDOWN_MS, units: 'ms|s(?:ec(?:ond)?s?)?|초', ms: true, zero_ok: false, phrases: 'cueCooldownMs|cue[-\s]?cooldown|쿨다운|cooldown'}
  - {id: forceAfter, min: MIN_FORCE_AFTER_MS, max: MAX_FORCE_AFTER_MS, units: 'ms|s(?:ec(?:ond)?s?)?|초', ms: true, zero_ok: false, phrases: 'forceAfterMs|force[-\s]?after|force[-\s]?hint|강제\s*힌트|강제\s*표시'}
"""
JAVA = """public static final int MIN_FONT=20,MAX_FONT=36;
public static final int MIN_TRANSCRIPT_LINES=3,MAX_TRANSCRIPT_LINES=8;
public static final int MIN_HINT_PAGE_LINES=4,MAX_HINT_PAGE_LINES=13;
public static final int MIN_TARGET_CHARS=240,MAX_TARGET_CHARS=1_100;
public static final long MIN_TTL_MS=1_000,MAX_TTL_MS=100_000;
public static final long MIN_AUTO_PAGE_MS=1_000,MAX_AUTO_PAGE_MS=100_000;
public static final long MIN_TRIGGER_QUIET_MS=500,MAX_TRIGGER_QUIET_MS=30_000;
public static final long MIN_CUE_COOLDOWN_MS=1_000,MAX_CUE_COOLDOWN_MS=120_000;
public static final long MIN_FORCE_AFTER_MS=1_000,MAX_FORCE_AFTER_MS=600_000;
public static LensDisplayPrefs defaults(int hintTargetChars){
    return new LensDisplayPrefs(26,26,4,11,20_000,20_000,5_000,240,true,0,0,0,true,2_500,10_000,180_000,AutoVoiceTrigger.defaults(),null);
}
public static AutoVoiceTrigger avDefaults(){return new AutoVoiceTrigger(false,true,List.of(),"ko",3,200,"general");}
int lines=pick(p.hintLines(),hintLines,3,9,"autoVoiceTrigger.hintLines"),chars=pick(p.hintChars(),hintChars,200,500,"autoVoiceTrigger.hintChars");
"""
NOVA = """public NovaFocusSettings{wakeWord=wakeWord.strip();range(utteranceQuietMs,500,5000);range(followupIdleMs,5000,120000);range(wakeListenTimeoutMs,3000,30000);if(answerLengthChars!=null)range(answerLengthChars,80,800);}
record Presentation{Presentation{range(charIntervalMs,50,160);range(maxVisibleLines,4,8);range(tailHoldMs,2000,15000);range(fadeMs,200,1000);}static Presentation defaults(){return new Presentation(true,80,6,true,5000,400);}}
record RecentContext{RecentContext{range(maxAgeSeconds,30,180);range(maxUtterances,1,12);range(tokenBudget,256,2000);}static RecentContext defaults(){return new RecentContext(true,180,12,2000);}}
record Memory{Memory{if(maxEvidence==null)maxEvidence=4;range(maxEvidence,1,8);}}
record T{T{timeoutMs=timeoutMs==null?2000:Math.max(500,Math.min(8000,timeoutMs));}}
static NovaFocusSettings defaults(){return new NovaFocusSettings(false,"x",1200,20000,12000);}
int effectiveAnswerLengthChars(){return answerLengthChars==null?400:answerLengthChars;}
"""
CARD = """static Request cueHint(int targetChars){
    int target=targetChars;
    int maxLines=Math.max(8,(int)Math.ceil(target/70.0)),minLines=Math.max(4,maxLines-4);
}
"""
UI_OK = """<input id="ld-cap-font" type="number" min="20" max="36" step="1" value="26">
<input id="ld-hint-font" type="number" min="20" max="36" step="1" value="26">
<input id="ld-cap-lines" type="number" min="3" max="8" step="1" value="4">
<input id="ld-cap-ttl" type="number" min="1" max="100" step="1" value="20">
<input id="ld-hint-lines" type="number" min="4" max="13" step="1" value="11">
<input id="ld-hint-ttl" type="number" min="1" max="100" step="1" value="20">
<input id="ld-auto-page" type="number" min="0" max="100" step="1" value="5">
<input id="ld-quiet" type="number" min="0.5" max="30" step="0.5" value="2.5">
<input id="ld-cooldown" type="number" min="1" max="120" step="1" value="10">
<input id="ld-force" type="number" min="1" max="600" step="1" value="180">
<input id="ld-hint-chars" type="number" min="240" max="1100" step="10" value="1000">
<input id="av-lines" type="number" min="3" max="9" step="1" value="3">
<input id="av-chars" type="number" min="200" max="500" step="1" value="200">
<input id="nf-max-evidence" type="number" min="1" max="8" step="1" value="4">
<input id="nf-recent-age" type="number" min="30" max="180" value="180">
<input id="nf-recent-count" type="number" min="1" max="12" value="12">
<input id="nf-recent-budget" type="number" min="256" max="2000" value="2000">
<input id="nf-answer-length" type="number" min="80" max="800" step="1" value="400">
<input id="nf-tcorr-timeout" type="number" min="500" max="8000" step="100" value="2000">
<input id="nf-quiet" type="number" min="500" max="5000" step="100" value="1200">
<input id="nf-idle" type="number" min="5000" max="120000" step="1000" value="20000">
<input id="nf-listen" type="number" min="3000" max="30000" step="1000" value="12000">
<input id="nf-speed" type="number" min="50" max="160" step="10" value="80">
<input id="nf-lines" type="number" min="4" max="8" step="1" value="6">
<input id="nf-hold" type="number" min="2" max="15" step="1" value="5">
<input id="nf-fade" type="number" min="200" max="1000" step="100" value="400">
"""
RECV = """const DISPLAY_DEFAULTS={transcriptFontPx:26,hintFontPx:26,transcriptMaxLines:4,hintPageLines:11};
transcriptMaxLines:clamp(d.transcriptMaxLines,3,8,DISPLAY_DEFAULTS.transcriptMaxLines),
const LENS_LINE_BUDGET=13,MIN_CAPTION_LINES=3;
function hintLineBudget(display,height=582,statusHeight=21,padding=28,gap=10){
"""
APP = "const m={transcriptMaxLines:'\uC804\uC0AC \uC904 \uC218\uB294 3~8\uC904\uB85C'};\n"
KNOB_OK = "| lens `DISPLAY_DEFAULTS` | transcriptMaxLines `4`, hintPageLines `11` |\n| lens clamp ranges | font `20\u201336`, transcriptLines `3\u20138`, hintPageLines `4\u201313`, hintTargetChars `240\u20131100` |\n"
YML_FIX = "conversate:\n  cue:\n    max-request-usd: ${CONVERSATE_MAX_REQUEST_USD:0.50}\n    accounts:\n      openai:\n        daily-budget-usd: ${CONVERSATE_OPENAI_DAILY_USD:5.00}\n      gemini:\n        daily-budget-usd: 0.50\n"
YML_FIX2 = "gpt-search:\n  brave:\n    monthly-quota: ${GPT_SEARCH_BRAVE_MONTHLY_QUOTA:2000}\n"
KNOB_YML_DRIFT = "| `conversate.cue.accounts.*.daily-budget-usd` | openai `0.50` / gemini `0.50` | `main/resources/app-fixture.yml` | - | drifted doc |\n| `conversate.cue.max-request-usd` | `0.25` | `main/resources/app-fixture.yml` | - | |\n"
KNOB_YML_CLEAN = "| `gpt-search.brave.monthly-quota` | **`950`** (runtime) | `main/resources/app2.yml` | trace | yml default 2000 unreachable |\n| `conversate.cue.max-request-usd` | `0.50` | `main/resources/app-fixture.yml` | - | |\n"


class T(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.w("docs/agents-rules/doc-tier-registry.yaml", REG)
        self.w("main/resources/static/assets/display/meta/index.html",
               '<meta name="viewport" content="width=600, height=600">\n'
               '<style>#hint{max-height:calc(1.25em * var(--hint-lines, 11));font-size:var(--hint-font, 26px)}'
               '#transcript{max-height:calc(1.25em * var(--cap-lines, 4));font-size:var(--cap-font, 26px)}</style>\n')
        self.w("main/java/LensDisplayPrefs.java", JAVA)
        self.w("main/java/NovaFocusSettings.java", NOVA)
        self.w("main/java/ConversateCardPrompt.java", CARD)
        self.w("main/resources/static/assets/display/meta/receiver.js", RECV)
        self.w("main/resources/static/assets/display/app.js", APP)
        self.w("main/resources/static/assets/display/index.html", UI_OK)
        self.w("docs/volatile-knobs.md", KNOB_OK)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def w(self, p, t):
        p = os.path.join(self.root, p)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(t)

    def run_items(self):
        reg = dtc.load_registry(self.root, os.path.join(self.root, "docs/agents-rules/doc-tier-registry.yaml"))
        rep = dtc.Report()
        dtc.check_anchors(self.root, reg, rep)
        dtc.check_geometry(self.root, reg, rep)
        dtc.check_knobs(self.root, reg, rep)
        dtc.check_yaml_mirror(self.root, reg, rep)
        dtc.check_css_defaults(self.root, reg, rep)
        dtc.check_ui_bounds(self.root, reg, rep)
        dtc.check_hint_lines(self.root, reg, rep)
        getattr(dtc, "check_range_claims", lambda *a: None)(self.root, reg, rep)
        getattr(dtc, "check_page_floor", lambda *a: None)(self.root, reg, rep)
        getattr(dtc, "check_no_scroll_absolute", lambda *a: None)(self.root, reg, rep)
        return rep.items

    def rules(self, sev="ERROR"):
        return sorted(i["rule"] for i in self.run_items() if i["sev"] == sev)

    def test_clean_tree_has_no_errors(self):
        self.assertEqual(self.rules(), [])

    def test_rule_revision_proposal_warns_and_competing_currents_hold(self):
        self.w("AGENTS.md", "active\nproposal\n")
        def revision(identifier, line, state, supersedes):
            return dict(id=identifier, key="worker.model", scope="desktop", value=identifier,
                        state=state, ref=dict(source="AGENTS.md", line=line,
                                               sha256=hashlib.sha256(identifier.encode()).hexdigest()),
                        supersedes=supersedes)

        rules = [revision("active", 1, "current", []), revision("proposal", 2, "proposal", ["active"])]
        self.w("docs/agents-rules/rule-revisions.json", json.dumps({"schemaVersion": 1, "rules": rules}))
        report = dtc.Report()
        dtc.check_rule_revisions(self.root, report)
        self.assertEqual(report.counts(), {"WARN:RULE_REVISION_REVIEW": 1})
        rules[1].update(state="current", supersedes=[])
        self.w("docs/agents-rules/rule-revisions.json", json.dumps({"schemaVersion": 1, "rules": rules}))
        report = dtc.Report()
        dtc.check_rule_revisions(self.root, report)
        self.assertEqual(report.counts(), {"ERROR:RULE_REVISION_HOLD": 2})

    def test_g2_size_leaking_into_mrbd_doc_is_error(self):
        self.w("docs/meta-display-notes.md", "# notes\n\uB80C\uC988 \uD654\uBA74\uC740 600x300 \uC774\uB2E4\n")
        self.assertIn("MRBD_GEOMETRY_CONFLICT", self.rules())

    def test_same_size_with_device_marker_is_allowed(self):
        self.w("docs/meta-display-notes.md", "Even G2 is 640x350, MRBD is 600x600\n")
        self.assertEqual(self.rules(), [])

    def test_t3_doc_needs_banner_but_its_sizes_are_not_errors(self):
        self.w("docs/research/EVEN-x.md", "# Even\n\uB80C\uC988 576x288\n")
        self.assertEqual(self.rules(), [])
        self.assertIn("T3_BANNER_MISSING", self.rules("WARN"))
        self.w("docs/research/EVEN-x.md", "# Even\n> DOC-TIER: T3 \u00b7 device=even-g2\n\uB80C\uC988 576x288\n")
        self.assertNotIn("T3_BANNER_MISSING", self.rules("WARN"))

    def test_t4_archive_is_ignored(self):
        self.w("docs/archive/old.md", "Meta Display 600x300\n")
        self.assertEqual(self.rules(), [])

    def test_anchor_drift_is_error(self):
        self.w("main/resources/static/assets/display/meta/index.html", '<meta name="viewport" content="width=600, height=300">\n')
        self.assertIn("T0_ANCHOR_DRIFT", self.rules())

    def test_knob_doc_drift_vs_code(self):
        self.w("docs/volatile-knobs.md", KNOB_OK.replace("transcriptLines `3\u20138`", "transcriptLines `1\u20138`"))
        self.assertEqual(self.rules(), ["KNOB_DOC_DRIFT"])

    def test_default_drift(self):
        self.w("docs/volatile-knobs.md", KNOB_OK.replace("hintPageLines `11`", "hintPageLines `9`"))
        self.assertEqual(self.rules(), ["KNOB_DOC_DRIFT"])

    def test_ui_text_drift(self):
        self.w("main/resources/static/assets/display/app.js", APP.replace("3~8", "1~8"))
        self.assertEqual(self.rules(), ["KNOB_UI_DRIFT"])

    def test_icon_size_is_not_lens_geometry(self):
        self.w("docs/meta-display-notes.md", "600x600 viewport; PNG icon 128x128 in manifest\n")
        self.assertEqual(self.rules(), [])

    def test_extra_path_brief_is_scanned(self):
        ext = os.path.join(self.root, "..", os.path.basename(self.root) + "-brief.txt")
        with open(ext, "w", encoding="utf-8") as f:
            f.write("Meta Ray-Ban Display lens is 600x300\n")
        try:
            reg = dtc.load_registry(self.root, os.path.join(self.root, "docs/agents-rules/doc-tier-registry.yaml"))
            rep = dtc.Report()
            dtc.check_geometry(self.root, reg, rep, [os.path.abspath(ext)])
            self.assertIn("MRBD_GEOMETRY_CONFLICT", [i["rule"] for i in rep.items])
        finally:
            os.remove(ext)

    def test_budget_overflow_warn(self):
        self.assertIn("LENS_BUDGET_OVERFLOW", self.rules("WARN"))

    def test_r1_yml_mirror_flags_doc_vs_yml_default(self):
        self.w("main/resources/app-fixture.yml", YML_FIX)
        self.w("docs/volatile-knobs.md", KNOB_OK + KNOB_YML_DRIFT)
        self.assertIn("KNOB_YML_DRIFT", self.rules("WARN"))

    def test_r1_runtime_marked_and_matching_cells_clean(self):
        self.w("main/resources/app-fixture.yml", YML_FIX)
        self.w("main/resources/app2.yml", YML_FIX2)
        self.w("docs/volatile-knobs.md", KNOB_OK + KNOB_YML_CLEAN)
        self.assertNotIn("KNOB_YML_DRIFT", self.rules("WARN"))
        self.assertEqual(self.rules(), [])

    def test_r3_css_var_literal_drift_is_error(self):
        self.w("docs/meta-display-x.md", "MRBD \uD78C\uD2B8\uB294 `var(--hint-lines, 8)` \uB192\uC774\uB85C \uC798\uB9B0\uB2E4\n")
        self.assertIn("CSS_DEFAULT_DRIFT", self.rules())

    def test_r3_prose_page_lines_is_warn(self):
        self.w("docs/meta-display-x.md", "Meta Display \uD78C\uD2B8\uB294 ~8 lines per page\n")
        self.assertIn("CSS_DEFAULT_DRIFT", self.rules("WARN"))
        self.assertNotIn("CSS_DEFAULT_DRIFT", self.rules())

    def test_r3_unbound_numbers_clean(self):
        self.w("docs/meta-display-y.md", "Meta Display: PNG icon 128x128, lens budget ~13 rendered lines shared\n")
        self.assertNotIn("CSS_DEFAULT_DRIFT", self.rules("WARN"))

    def test_r5_first_backticked_range_after_label_is_bound(self):
        self.w("docs/volatile-knobs.md",
               "| lens clamp ranges | font `20\u201336`, transcriptLines `1\u20138`, hintPageLines `4\u201313`, hintTargetChars `240\u20131100` |\n")
        self.assertIn("KNOB_DOC_DRIFT", self.rules())

    def test_r5_parenthetical_range_not_bound(self):
        self.w("docs/volatile-knobs.md",
               "| lens clamp ranges | font `20\u201336`, transcriptLines (patch accepts `1\u20138` \u2192 floor) canonical `3\u20138`, hintPageLines `4\u201313`, hintTargetChars `240\u20131100` |\n")
        self.assertNotIn("KNOB_DOC_DRIFT", self.rules())

    def test_r2_matching_ui_is_clean(self):
        self.assertNotIn("UI_BOUND_DRIFT", self.rules("WARN"))
        self.assertNotIn("UI_DEFAULT_DRIFT", self.rules("WARN"))

    def test_r2_ui_narrower_subset_is_warn(self):
        self.w("main/resources/static/assets/display/index.html",
               UI_OK.replace('id="ld-quiet" type="number" min="0.5"', 'id="ld-quiet" type="number" min="1"'))
        self.assertIn("UI_BOUND_DRIFT", self.rules("WARN"))
        self.assertNotIn("UI_BOUND_DRIFT", self.rules())

    def test_r2_ui_wider_than_server_is_error(self):
        self.w("main/resources/static/assets/display/index.html",
               UI_OK.replace('id="ld-cap-lines" type="number" min="3" max="8"', 'id="ld-cap-lines" type="number" min="3" max="9"'))
        self.assertIn("UI_BOUND_DRIFT", self.rules())

    def test_r2_js_lensseconds_narrower_is_warn(self):
        self.w("main/resources/static/assets/display/app.js",
               APP + "const q=rd('ld-quiet',()=>lensSeconds('ld-quiet',false,1,30));\n")
        self.assertIn("UI_BOUND_DRIFT", self.rules("WARN"))
        self.assertNotIn("UI_BOUND_DRIFT", self.rules())

    def test_r2_ui_default_drift_is_warn(self):
        self.w("main/resources/static/assets/display/index.html",
               UI_OK.replace('id="ld-force" type="number" min="1" max="600" step="1" value="180"',
                             'id="ld-force" type="number" min="1" max="600" step="1" value="60"'))
        self.assertIn("UI_DEFAULT_DRIFT", self.rules("WARN"))
        self.assertNotIn("UI_BOUND_DRIFT", self.rules())

    def test_r4_fixed_lines_claim_is_warn(self):
        self.w("docs/meta-display-x.md", "Meta Ray-Ban Display \uD78C\uD2B8\uB294 \uD56D\uC0C1 6~10\uC904\uB85C \uC0DD\uC131\uB41C\uB2E4\n")
        self.assertIn("HINT_LINES_FIXED_CLAIM", self.rules("WARN"))
        self.assertNotIn("HINT_LINES_FIXED_CLAIM", self.rules())

    def test_r4_formula_or_target_chars_mention_is_clean(self):
        self.w("docs/meta-display-x.md",
               "Meta Display cue hint: default 11\u201315 lines at target 1000, minLines\u2013maxLines derived from hint-target-chars\n")
        self.assertNotIn("HINT_LINES_FIXED_CLAIM", self.rules("WARN"))

    def test_r4_other_device_doc_is_not_counted(self):
        self.w("docs/research/EVEN-x.md", "> DOC-TIER: T3 \u00b7 device=even-g2\nEven G2 Meta Display \uD78C\uD2B8\uB294 4~8\uC904 \uACE0\uC815 \uC0DD\uC131\uC774\uB2E4\n")
        self.assertNotIn("HINT_LINES_FIXED_CLAIM", self.rules("WARN"))

    def test_r4_display_knob_phrasing_is_not_generation_claim(self):
        self.w("docs/meta-display-x.md", "MRBD \uD78C\uD2B8 \uD398\uC774\uC9C0 \uC904 \uC218\uB294 4~13\uC904\uC774\uB2E4\n")
        self.assertNotIn("HINT_LINES_FIXED_CLAIM", self.rules("WARN"))

    def test_r1_glob_ssot_value_absent_is_warn(self):
        self.w("main/resources/app-glob-a.yml", "focus:\n  memory:\n    embedding:\n      local-enabled: false\n")
        self.w("main/resources/app-glob-b.yml", "focus:\n  memory:\n    embedding:\n      local-enabled: ${FOCUS_MEMORY_LOCAL_ENABLED:false}\n")
        self.w("docs/volatile-knobs.md", KNOB_OK + "| `focus.memory.embedding.local-enabled` | `true` | `app-glob*.yml` | - | drift |\n")
        self.assertIn("KNOB_YML_DRIFT", self.rules("WARN"))

    def test_r1_glob_ssot_value_present_is_clean(self):
        self.w("main/resources/app-glob-a.yml", "focus:\n  memory:\n    embedding:\n      local-enabled: false\n")
        self.w("main/resources/app-glob-b.yml", "focus:\n  memory:\n    embedding:\n      local-enabled: ${FOCUS_MEMORY_LOCAL_ENABLED:false}\n")
        self.w("docs/volatile-knobs.md", KNOB_OK + "| `focus.memory.embedding.local-enabled` | `false` | `app-glob*.yml` | - | ok |\n")
        self.assertNotIn("KNOB_YML_DRIFT", self.rules("WARN"))
        self.assertNotIn("KNOB_YML_GLOB_MISS", self.rules("WARN"))

    def test_r6_drifted_lens_ranges_are_warn(self):
        self.w("docs/T1-lens-rules.md", "- \uB80C\uC988 \uD45C\uC2DC \uBC94\uC704: \uD78C\uD2B8 4~8\uC904, \uAE00\uC790 26~30px, \uC870\uC6A9\uC2DC\uAC04 1~30\uCD08\n")
        hits = [i for i in self.run_items() if i["rule"] == "DOC_RANGE_CLAIM_DRIFT"]
        self.assertEqual(len(hits), 3)
        self.assertTrue(all(i["sev"] == "WARN" for i in hits))

    def test_r6_matching_range_is_clean(self):
        self.w("docs/T1-lens-rules.md",
               "- \uB80C\uC988 \uD45C\uC2DC \uBC94\uC704: \uD78C\uD2B8 4~13\uC904, \uC804\uC0AC 3~8\uC904, \uAE00\uC790 20~36px, \uC870\uC6A9\uC2DC\uAC04 0.5~30\uCD08, \uCFE8\uB2E4\uC6B4 1~120\uCD08\n")
        self.assertNotIn("DOC_RANGE_CLAIM_DRIFT", self.rules("WARN"))

    def test_r6_t3_and_other_device_docs_not_counted(self):
        self.w("docs/research/EVEN-x.md",
               "> DOC-TIER: T3 \u00b7 device=even-g2\n\uB80C\uC988 \uD78C\uD2B8 4~8\uC904 \uAE00\uC790 26~30px \uC870\uC6A9\uC2DC\uAC04 1~30\uCD08\n")
        self.assertNotIn("DOC_RANGE_CLAIM_DRIFT", self.rules("WARN"))

    def test_r6_unitless_and_unrelated_knob_ranges_clean(self):
        self.w("docs/T1-lens-rules.md",
               "- \uB80C\uC988 \uD78C\uD2B8 4~8 \uC218\uC900, \uCD5C\uADFC \uBB38\uB9E5 30~180\uCD08, \uD1A0\uD070 2~10\uC790\n")
        self.assertNotIn("DOC_RANGE_CLAIM_DRIFT", self.rules("WARN"))

    def test_r6_r4_reported_line_is_not_double_counted(self):
        self.w("docs/meta-display-x.md", "Meta Ray-Ban Display \uD78C\uD2B8\uB294 \uD56D\uC0C1 6~10\uC904\uB85C \uC0DD\uC131\uB41C\uB2E4\n")
        self.assertIn("HINT_LINES_FIXED_CLAIM", self.rules("WARN"))
        self.assertNotIn("DOC_RANGE_CLAIM_DRIFT", self.rules("WARN"))

    def test_r6_any_device_line_needs_mrbd_context(self):
        self.w("docs/plain-note.md", "\uC870\uC6A9\uC2DC\uAC04 1~30\uCD08\n")
        self.assertNotIn("DOC_RANGE_CLAIM_DRIFT", self.rules("WARN"))
        self.w("docs/plain-note.md", "Meta Display \uC870\uC6A9\uC2DC\uAC04 1~30\uCD08\n")
        self.assertIn("DOC_RANGE_CLAIM_DRIFT", self.rules("WARN"))

    def test_r7_stale_page_floor_en_is_warn(self):
        self.w("docs/meta-display-x.md", "Fold display timing (20 s hold, ~2 s page floor, 2.5 s quiet)\n")
        hits = [i for i in self.run_items() if i["rule"] == "PAGE_FLOOR_CLAIM_DRIFT"]
        self.assertEqual(len(hits), 1)
        self.assertTrue(all(i["sev"] == "WARN" for i in hits))
        self.assertIn("1000", hits[0]["msg"])

    def test_r7_stale_page_floor_ko_is_warn(self):
        self.w("docs/meta-display-x.md", "Fold \uC548\uACBD \uD45C\uC2DC \uC124\uC815: ~2\uCD08 \uD398\uC774\uC9C0 \uD558\uD55C\n")
        self.assertIn("PAGE_FLOOR_CLAIM_DRIFT", self.rules("WARN"))

    def test_r7_matching_floor_and_ms_form_clean(self):
        self.w("docs/meta-display-x.md",
               "page interval floor 1s (0=off, default 5s)\n\uD398\uC774\uC9C0 \uAC04\uACA9 \uD558\uD55C 1000ms\n")
        self.assertNotIn("PAGE_FLOOR_CLAIM_DRIFT", self.rules("WARN"))

    def test_r7_any_doc_needs_lens_context(self):
        self.w("docs/plain-note.md", "~2 s page floor\n")
        self.assertNotIn("PAGE_FLOOR_CLAIM_DRIFT", self.rules("WARN"))
        self.w("docs/plain-note.md", "Fold \uC548\uACBD \uD45C\uC2DC \uC124\uC815 ~2 s page floor\n")
        self.assertIn("PAGE_FLOOR_CLAIM_DRIFT", self.rules("WARN"))

    def test_r7_t3_other_device_not_counted(self):
        self.w("docs/research/EVEN-x.md", "> DOC-TIER: T3 \u00b7 device=even-g2\n~2 s page floor\n")
        self.assertNotIn("PAGE_FLOOR_CLAIM_DRIFT", self.rules("WARN"))

    def test_r8_absolute_no_scroll_doc_claim_is_warn(self):
        self.w("docs/T1-runtime.md", "- OFFICIAL: scroll/composer exist - do not absolutize \"no scroll\"\n")
        self.w("docs/meta-display-x.md", "MRBD \uB80C\uC988\uB294 \uC2A4\uD06C\uB864 \uC785\uB825\uC774 \uC5C6\uB2E4\n")
        hits = [i for i in self.run_items() if i["rule"] == "NO_SCROLL_ABSOLUTE"]
        self.assertEqual(len(hits), 1)
        self.assertIn("T1", hits[0]["msg"])

    def test_r8_code_comment_claim_is_warn(self):
        self.w("docs/T1-runtime.md", "- OFFICIAL: scroll exist - do not absolutize \"no scroll\"\n")
        self.w("main/resources/static/assets/display/meta/receiver.js",
               RECV + "// \uB80C\uC988\uB294 \uC2A4\uD06C\uB864 \uC785\uB825\uC774 \uC5C6\uB2E4\n")
        self.assertIn("NO_SCROLL_ABSOLUTE", self.rules("WARN"))

    def test_r8_absolutize_quoting_line_is_clean(self):
        self.w("docs/T1-runtime.md", "- OFFICIAL: scroll exist - do not absolutize \"no scroll\"\n")
        self.w("docs/meta-display-x.md", "note: do not absolutize \"no scroll\" per T1\n")
        self.assertNotIn("NO_SCROLL_ABSOLUTE", self.rules("WARN"))

    def test_r8_no_t1_proof_inactive(self):
        self.w("docs/meta-display-x.md", "MRBD \uB80C\uC988\uB294 \uC2A4\uD06C\uB864 \uC785\uB825\uC774 \uC5C6\uB2E4\n")
        self.assertNotIn("NO_SCROLL_ABSOLUTE", self.rules("WARN"))


if __name__ == "__main__":
    unittest.main()
