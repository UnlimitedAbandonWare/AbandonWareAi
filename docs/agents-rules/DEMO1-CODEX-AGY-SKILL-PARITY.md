# Codex and Antigravity skill parity

The repo copy in `.agents/skills` defines the shared skill. Use the existing sync command to compare canonical file hashes against each host.

```powershell
python -B scripts/codex_skills_sync.py --parity --skills demo1-vibe-max-agency,demo1-swe21-sol-orchestrator
```

The parity report shows each host's missing, divergent, and in-sync skills. Its host-only counts are inventory only. For an Antigravity install, pass `--host antigravity --target <explicit-directory> --skills <id> --apply`. An existing same-name Antigravity skill with different content requires review. Sync verifies copied hashes before reporting success.
