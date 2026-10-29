#!/usr/bin/env python3
"""Fail closed on invalid/failed previews and render bounded Markdown evidence."""
import html
import json
import os
from pathlib import Path
import sys


def summarize(source: Path, destination: Path) -> None:
    result = json.loads(source.read_text(encoding="utf-8"))
    payload = result.get("properties", result)
    status = payload.get("status", result.get("status"))
    if status != "Succeeded" or result.get("error") or payload.get("error"):
        raise ValueError(f"What-if did not succeed: {status!r}. Inspect the raw report.")
    changes = payload.get("changes")
    if not isinstance(changes, list):
        raise ValueError("What-if response is missing its changes array.")
    allowed = {"Create", "Delete", "Modify", "Deploy", "Ignore", "NoChange", "Unsupported"}
    counts: dict[str, int] = {}
    lines = []
    for change in changes:
        kind = change.get("changeType")
        if kind not in allowed:
            raise ValueError(f"Unexpected change type: {kind!r}")
        counts[kind] = counts.get(kind, 0) + 1
        lines.append(f"{kind}: {change.get('resourceId', '(resource ID unavailable)')}")
    summary = ", ".join(f"{key}: {value}" for key, value in sorted(counts.items()))
    summary = summary or "No resource changes predicted."
    body = (
        "<!-- bicep-what-if -->\n### Bicep subscription what-if\n\n"
        f"Commit: `{os.environ.get('GITHUB_SHA', 'local')}`\n\n"
        f"{summary}\n\n"
        "Review the full JSON artifact and diagnostics before approving production. "
        "This preview is a point-in-time prediction; it does not lock Azure state.\n\n"
        "<details><summary>Resource changes (first 100)</summary>\n\n<pre>"
        + html.escape("\n".join(lines[:100]))[:18000]
        + "</pre>\n</details>\n\n"
        "<details><summary>Raw preview excerpt (full JSON in artifact)</summary>\n\n<pre>"
        + html.escape(json.dumps(result, indent=2))[:18000]
        + "</pre>\n</details>\n"
    )
    blocked = counts.get("Delete", 0) or counts.get("Unsupported", 0)
    if blocked:
        body += "\n**Blocked: deletion or unsupported changes require investigation.**\n"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(body, encoding="utf-8")
    if blocked:
        raise ValueError("Deletion or unsupported changes detected; deployment is blocked.")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: summarize-what-if.py INPUT.json OUTPUT.md")
    try:
        summarize(Path(sys.argv[1]), Path(sys.argv[2]))
    except (OSError, ValueError, TypeError, AttributeError) as error:
        sys.exit(f"ERROR: {error}")
