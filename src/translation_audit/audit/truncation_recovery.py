"""Tolerant extraction of complete Issue objects from a truncated response.

A truncated JSON array is not valid JSON, but it often contains one or more
complete issue objects before the cut.  This module extracts only balanced,
individually decodable objects; it never appends a closing brace, invents
fields, or repairs text.
"""

from __future__ import annotations

import json
from typing import Any


def extract_complete_issues(text: str) -> dict[str, Any]:
    if not isinstance(text, str) or not text.strip():
        return {
            "issues": [],
            "array_found": False,
            "trailing_partial_object": False,
            "scanned_characters": 0,
        }
    value = text.strip()
    if value.startswith("```"):
        lines = value.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        value = "\n".join(lines)
    issues_key = value.find('"issues"')
    if issues_key < 0:
        return {
            "issues": [],
            "array_found": False,
            "trailing_partial_object": False,
            "scanned_characters": len(value),
        }
    array_start = value.find("[", issues_key)
    if array_start < 0:
        return {
            "issues": [],
            "array_found": False,
            "trailing_partial_object": False,
            "scanned_characters": len(value),
        }

    issues: list[dict[str, Any]] = []
    depth = 0
    object_start: int | None = None
    in_string = False
    escaped = False
    array_closed = False
    trailing_partial = False
    index = array_start + 1
    while index < len(value):
        char = value[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            index += 1
            continue
        if char == "{":
            if depth == 0:
                object_start = index
            depth += 1
            index += 1
            continue
        if char == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and object_start is not None:
                    candidate = value[object_start : index + 1]
                    try:
                        parsed = json.loads(candidate)
                    except ValueError:
                        parsed = None
                    if isinstance(parsed, dict):
                        issues.append(parsed)
                    object_start = None
            index += 1
            continue
        if char == "]" and depth == 0:
            array_closed = True
            break
        index += 1
    if object_start is not None or depth > 0:
        trailing_partial = True
    return {
        "issues": issues,
        "array_found": True,
        "array_closed": array_closed,
        "trailing_partial_object": trailing_partial,
        "scanned_characters": index,
        "trailing_text": value[index : index + 200],
    }


__all__ = ["extract_complete_issues"]
