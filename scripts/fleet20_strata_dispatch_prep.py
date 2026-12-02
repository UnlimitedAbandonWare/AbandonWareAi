"""
Generates 20 disjoint Devin dispatch briefs for Strata Cleanup.
Destination: C:\\Users\\nninn\\Downloads\\PASTE_DEVIN_strata_XX_*.txt
"""
import os
import sys

PRESET = "@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency @demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption @demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context @demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis @search-zero-result-recovery @safe-source-edit @compile-verify-smoke @start-rag-reload @positive-negative-neutral-judge @SKILL.md"

FLEET = [
    ("01", "cline", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_01_CLINE.md",
     "Backup .cline and .clinerules to D:\\auto\\strata-20261123\\cline and safely prune local folders after verifying file counts."),
    ("02", "windsurf", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_02_WINDSURF.md",
     "Backup .windsurf to D:\\auto\\strata-20261123\\windsurf and safely prune local folder after verification."),
    ("03", "greptile", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_03_GREPTILE.md",
     "Backup .greptile to D:\\auto\\strata-20261123\\greptile and safely prune local folder after verification."),
    ("04", "subgradle", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_04_SUB_GRADLE.md",
     "Backup .gradle-devin-sub-* and .gradle-grokbot-* to D:\\auto\\strata-20261123\\subgradle and safely prune them (exclude main .gradle)."),
    ("05", "patchartifacts", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_05_PATCH_ARTIFACTS.md",
     "Backup _patch_artifacts and .archive to D:\\auto\\strata-20261123\\patch_artifacts and prune."),
    ("06", "candidates", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_06_CANDIDATES.md",
     "Backup candidate-artifacts and autoevolve_debug to D:\\auto\\strata-20261123\\candidates and prune."),
    ("07", "validation", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_07_VALIDATION.md",
     "Backup pki-validation and rule-breaker to D:\\auto\\strata-20261123\\legacy_validation and prune."),
    ("08", "proctoolkit", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_08_PROCTOOLS.md",
     "Backup proc-toolkit to D:\\auto\\strata-20261123\\proc-toolkit and prune."),
    ("09", "rootbak", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_09_ROOT_BAK.md",
     "Move root-level *.bak-*, *.preimage.md, *.tmp* to D:\\auto\\strata-20261123\\root_backups (preserve active AGENTS.md/GEMINI.md)."),
    ("10", "backupsl12", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_10_BACKUPS_L12.md",
     "Backup backups/loop-20261112-* to D:\\auto\\strata-20261123\\backups and prune from repo."),
    ("11", "backupsold", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_11_BACKUPS_OLD.md",
     "Backup all pre-2026-11-11 folders in backups/ to D:\\auto\\strata-20261123\\backups and prune."),
    ("12", "scratch", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_12_SCRATCH.md",
     "Backup expired pre-2026-11-15 test directories in scratch/ to D:\\auto\\strata-20261123\\scratch and prune."),
    ("13", "logs", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_13_LOGS.md",
     "Backup rolled .log.gz and logs older than 7 days in logs/ to D:\\auto\\strata-20261123\\logs and prune (never touch active open logs)."),
    ("14", "patchdrop", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_14_PATCHDROP.md",
     "Archive finished patches in __patch_drop__/ to D:\\auto\\strata-20261123\\patchdrop (keep source-edit-locks intact)."),
    ("15", "handoff", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_15_HANDOFF.md",
     "Archive stale pre-2026-11-10 handoff packs to D:\\auto\\strata-20261123\\handoff (never touch LIVE_STATE.md or DOT_MEMORY_PACK.md)."),
    ("16", "vardebug", "data/agent-handoff/devin-fleet-20261123/LOG_DEVIN_16_VAR_DEBUG.md",
     "Archive safe-cleanup reports in var/debug/ to D:\\auto\\strata-20261123\\vardebug (never touch var/meta-display-db/lmsdb*)."),
    ("17", "receipt", "data/agent-handoff/devin-fleet-20261123/REPORT_DEVIN_17_BACKUP_RECEIPT.md",
     "Audit all backed-up items in D:\\auto\\strata-20261123, verify file counts, calculate total backed up GB, and issue backup receipt."),
    ("18", "sourceguard", "data/agent-handoff/devin-fleet-20261123/REPORT_DEVIN_18_SOURCE_INTEGRITY.md",
     "Verify SHA-256 integrity of main/java, main/resources, src/, build.gradle, .secrets, and lmsdb (assert zero unintended mutation)."),
    ("19", "healthcheck", "data/agent-handoff/devin-fleet-20261123/REPORT_DEVIN_19_SERVICE_HEALTH.md",
     "Verify live health of port 18180 /chat and port 18182 HUD, confirming zero service interruption throughout operation."),
    ("20", "manifest", "data/agent-handoff/devin-fleet-20261123/PRUNE_STRATA_20261123_MANIFEST.json",
     "Compile final multi-agent manifest PRUNE_STRATA_20261123_MANIFEST.json from reports 01 through 19 and summarize reclaimed space.")
]

def main():
    inbox = r"C:\Users\nninn\Downloads"
    os.makedirs(inbox, exist_ok=True)
    
    # Ensure log directory will exist
    os.makedirs(r"C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\devin-fleet-20261123", exist_ok=True)

    for num, tag, log_path, desc in FLEET:
        filename = f"PASTE_DEVIN_strata_{num}_{tag}.txt"
        filepath = os.path.join(inbox, filename)
        
        content = f"""{PRESET}

# DISPATCH HEADER (devin-dispatch, non-interactive run)
- This is an unattended one-shot run: do NOT ask questions; make reasonable decisions and proceed.
- Finish every item in the brief's Acceptance section and verify it.
- Never read or print .env files or secrets. No git writes (no commit/push/reset/checkout).

# Devin-{num}: Strata Cleanup - {tag}
Access: edit
수정 허용/대상: {log_path}
상태: QUEUED #{int(num)}
Scope: {desc}
Project Root: C:\\AbandonWare\\demo-1\\demo-1\\src
Backup Root: D:\\auto\\strata-20261123

Task:
1. Ensure target directory under D:\\auto\\strata-20261123\\ exists.
2. Use robocopy <source> <target> /e /z /b /mt:8 or PowerShell Copy-Item to transfer data safely.
3. Verify file counts and byte sizes match between source and destination.
4. Only upon successful verification, remove local obsolete files.
5. Record details (file counts, reclaimed MB, status) into {log_path}.

Acceptance:
1. Target items are 100% safely backed up to D:\\auto\\strata-20261123.
2. Local obsolete files are cleanly pruned.
3. No active source code (main/java, src/), secrets, or H2 DB are touched.
4. {log_path} exists with verified results.

End with STATUS: DONE and Acceptance: evidence.
"""
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content.strip() + "\n")
        print(f"Generated {filename}")

if __name__ == "__main__":
    main()
