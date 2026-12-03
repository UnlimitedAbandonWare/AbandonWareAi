# Heretic experiment isolation

`p-e-w/heretic` edits model weights directly (including abliteration-style refusal/behavior edits). GGUF quantization only changes how those weights are represented; quantizing or exporting a Heretic checkpoint preserves the experiment's weight edits. Treat every Heretic-derived artifact as experimental until a separate human promotion decision.

## Hard isolation boundary

- Keep Heretic inputs, working files, exports, experiment records, and Ollama tags in an experiment-only directory and tag namespace. Do not place them in production model directories, production Ollama tags, shared inference listeners, or Rule Breaker profile candidates.
- The production text-only coding GGUF pins are `E:\models\gguf\Qwen3.8-27B-UD-Q4_K_M.gguf` (SHA-256 `1bce504dfecd84153666928a41d8a66706f0158d3a317bc5196b72819d7dc529`) and `E:\models\gguf\Qwen3.6-27B-Q4_K_M.gguf` (SHA-256 `5ed60d0af4650a854b1755bd392f9aef4872643dc25a254bc68043fa638392a0`). Never overwrite those files, reuse their filenames for an experiment, or substitute experimental weights behind the same tag.
- The approved coding Modelfiles intentionally omit `mmproj` and `ADAPTER` entries. Do not use them as wrappers for experimental weights; a Heretic experiment requires its own separately reviewed Modelfile and tag.
- Use offline or synthetic prompts only. Do not send secrets, production transcripts, personal data, or live user traffic into an experiment.
- Heretic experiments must not run on the shared production listeners (`:11434`, `:11437`, `:11438`). Use a temporary loopback-only experiment instance, keep concurrency at one, and unload the experimental model when finished.
- Broad guardrail removal is forbidden. Experiments may not target bypassing secret redaction, policy hard-denies, authentication limits, human approval gates, or production safety controls.

## Required experiment record

Before any experimental run, record the upstream checkpoint and hash, exact Heretic version/commit and configuration, operator, timestamp, host/GPU, output path, output SHA-256, quantization command, template/system defaults, and whether multimodal projector files were included or omitted. Keep the record with the experiment, not in production configuration.

## Promotion rule

Automatic promotion into `rb.config.json`, `profiles/*.profile.json`, production Modelfiles, shared listeners, or candidate lists is forbidden. A proposed production model needs separate human review plus coding, JSON-format, safety, provenance, resource-admission, and rollback evidence. Until that review passes, production continues to use the reviewed non-Heretic pins above.