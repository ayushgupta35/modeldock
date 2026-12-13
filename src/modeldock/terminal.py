from __future__ import annotations

import json
import os
import re
import shutil
import sys
from typing import Any, Iterable, Sequence, TextIO


RESET = "\033[0m"
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
DIM = "\033[2m"
BOLD = "\033[1m"
CYAN = "\033[36m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"


def _is_tty(stream: TextIO) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, OSError):
        return False


class Terminal:
    def __init__(self, *, stream: TextIO | None = None, no_color: bool = False):
        self.stream = stream or sys.stdout
        self.no_color = no_color or bool(os.environ.get("NO_COLOR"))
        self.color = (
            not self.no_color
            and _is_tty(self.stream)
            and os.environ.get("TERM", "") != "dumb"
        )

    def style(self, text: str, code: str) -> str:
        return f"{code}{text}{RESET}" if self.color else text

    def heading(self, text: str) -> None:
        print(self.style(text, BOLD + CYAN), file=self.stream)

    def note(self, text: str) -> None:
        print(self.style(text, DIM), file=self.stream)

    def status(self, value: str) -> str:
        normalized = value.lower()
        if self.color:
            if normalized in {
                "ok",
                "ready",
                "available",
                "configured",
                "complete",
                "measured",
                "added",
                "reused",
            }:
                return self.style("✓", GREEN)
            if normalized in {"manual", "unknown", "unavailable", "dry-run", "skipped"}:
                return self.style("!", YELLOW)
            if normalized in {"failed", "error", "blocked"}:
                return self.style("✗", RED)
            return self.style("·", DIM)
        return {
            "ok": "OK",
            "ready": "READY",
            "available": "AVAILABLE",
            "configured": "CONFIGURED",
            "complete": "COMPLETE",
            "measured": "MEASURED",
            "added": "ADDED",
            "reused": "REUSED",
            "manual": "MANUAL",
            "unknown": "UNKNOWN",
            "unavailable": "UNAVAILABLE",
            "dry-run": "DRY-RUN",
            "skipped": "SKIPPED",
            "failed": "FAILED",
            "error": "ERROR",
            "blocked": "BLOCKED",
        }.get(normalized, normalized.upper())

    def table(
        self,
        headers: Sequence[str],
        rows: Iterable[Sequence[Any]],
        *,
        align_right: set[int] | None = None,
    ) -> None:
        rendered = [[str(item) for item in row] for row in rows]
        widths = [len(ANSI_RE.sub("", str(header))) for header in headers]
        for row in rendered:
            for index, value in enumerate(row[: len(widths)]):
                widths[index] = max(widths[index], len(ANSI_RE.sub("", value)))
        align_right = align_right or set()

        def line(row: Sequence[str]) -> str:
            cells = []
            for index, value in enumerate(row):
                cell = value.rjust(widths[index]) if index in align_right else value.ljust(widths[index])
                cells.append(cell)
            return "  " + "  ".join(cells)

        print(self.style(line([str(header) for header in headers]), BOLD), file=self.stream)
        print(self.style("  " + "  ".join("-" * width for width in widths), DIM), file=self.stream)
        for row in rendered:
            print(line(row), file=self.stream)

    def key_values(self, rows: Iterable[tuple[str, Any]]) -> None:
        values = [(str(key), _display_value(value)) for key, value in rows]
        width = max((len(key) for key, _ in values), default=0)
        for key, value in values:
            print(f"  {key.ljust(width)}  {value}", file=self.stream)


def _display_value(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if value is None:
        return "—"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def compact_bytes(value: Any) -> str:
    try:
        amount = int(value)
    except (TypeError, ValueError):
        return _display_value(value)
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    number = float(amount)
    for unit in units:
        if abs(number) < 1024 or unit == units[-1]:
            return f"{number:.1f} {unit}" if unit != "B" else f"{int(number)} B"
        number /= 1024
    return str(value)


def terminal_width(stream: TextIO | None = None) -> int:
    try:
        return max(60, shutil.get_terminal_size((100, 24)).columns)
    except OSError:
        return 100
