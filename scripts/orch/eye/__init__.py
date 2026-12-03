"""Unified Process-Explorer-inspired Agent Observation & Command Bus (scripts.orch.eye)."""
from __future__ import annotations

from scripts.orch.eye.hysteresis_governor import (
    evaluate_hysteresis_admission,
    inspect_registered_sol_models,
    resolve_model_without_mutation,
)
from scripts.orch.eye.port_server_guard import (
    collect_port_table,
    precheck_server_restart,
    verify_post_restart,
)
from scripts.orch.eye.schema import (
    ADMISSION_SCHEMA,
    CANONICAL_STATES,
    DELTA_SCHEMA,
    LEGACY_TO_CANONICAL,
    SERVER_GUARD_SCHEMA,
    SNAPSHOT_SCHEMA,
    compute_state_hash,
    fit_utf8_budget,
    redact_argv,
    redact_text,
)
from scripts.orch.eye.snapshot_bus import (
    build_live_snapshot,
    compute_delta,
    get_shared_snapshot,
    query_eye,
)
from scripts.orch.eye.state_classifier import (
    classify_canonical_state,
    link_and_classify_workspace,
)
from scripts.orch.eye.tree_collapser import (
    build_logical_trees,
    classify_root_kind,
    collect_raw_process_table,
)
from scripts.orch.eye.win32_identity import (
    check_parent_child_edge,
    current_host_hash,
    epoch_sec_to_filetime_ticks,
    filetime_ticks_to_epoch_ms,
    make_instance_uid,
    probe_win32_pid,
    verify_process_identity,
)

__all__ = [
    "ADMISSION_SCHEMA",
    "CANONICAL_STATES",
    "DELTA_SCHEMA",
    "LEGACY_TO_CANONICAL",
    "SERVER_GUARD_SCHEMA",
    "SNAPSHOT_SCHEMA",
    "build_live_snapshot",
    "build_logical_trees",
    "check_parent_child_edge",
    "classify_canonical_state",
    "classify_root_kind",
    "collect_port_table",
    "collect_raw_process_table",
    "compute_delta",
    "compute_state_hash",
    "current_host_hash",
    "epoch_sec_to_filetime_ticks",
    "evaluate_hysteresis_admission",
    "filetime_ticks_to_epoch_ms",
    "fit_utf8_budget",
    "get_shared_snapshot",
    "inspect_registered_sol_models",
    "link_and_classify_workspace",
    "make_instance_uid",
    "precheck_server_restart",
    "probe_win32_pid",
    "query_eye",
    "redact_argv",
    "redact_text",
    "resolve_model_without_mutation",
    "verify_post_restart",
    "verify_process_identity",
]
