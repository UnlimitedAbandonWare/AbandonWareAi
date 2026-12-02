# -*- coding: utf-8 -*-
"""Local JSON checks for proc-toolkit result.json. No extra deps."""
from __future__ import annotations

ERROR_CLASSES = ("crash", "zombie", "timeout", "permission", "schema")
TOOLS = ("portscan", "proctree", "textparse", "errnorm")
CASES = ERROR_CLASSES

REQUIRED_TOP = ("tool", "impl", "case", "ok", "findings", "errors")


def validate_result(doc: object) -> list[str]:
    errs: list[str] = []
    if not isinstance(doc, dict):
        return ["result is not an object"]
    for key in REQUIRED_TOP:
        if key not in doc:
            errs.append(f"missing key {key}")
    tool = doc.get("tool")
    if tool not in TOOLS:
        errs.append(f"invalid tool {tool!r}")
    case = doc.get("case")
    if case not in CASES:
        errs.append(f"invalid case {case!r}")
    if doc.get("error_class") not in (None, "", *ERROR_CLASSES):
        errs.append(f"invalid error_class {doc.get('error_class')!r}")
    findings = doc.get("findings")
    if findings is None:
        pass
    elif not isinstance(findings, list):
        errs.append("findings must be a list")
    errors = doc.get("errors")
    if errors is None:
        errs.append("errors must be a list")
    elif not isinstance(errors, list):
        errs.append("errors must be a list")
    else:
        for i, item in enumerate(errors):
            if not isinstance(item, dict):
                errs.append(f"errors[{i}] not an object")
                continue
            klass = item.get("error_class")
            if klass not in ERROR_CLASSES:
                errs.append(f"errors[{i}].error_class invalid: {klass!r}")
            if "message" in item and item["message"] is not None and not isinstance(item["message"], str):
                errs.append(f"errors[{i}].message not a string")
    return errs


def collected_classes(doc: dict) -> set[str]:
    out: set[str] = set()
    top = doc.get("error_class")
    if top in ERROR_CLASSES:
        out.add(top)
    for item in doc.get("errors") or []:
        if isinstance(item, dict) and item.get("error_class") in ERROR_CLASSES:
            out.add(item["error_class"])
    return out
