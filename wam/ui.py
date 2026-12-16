"""Console output helpers: colours, tables, prompts."""

from __future__ import annotations

import os
import re
import shutil
import sys
from typing import Sequence, Union

_COLORS = {"green": "32", "yellow": "33", "red": "31", "cyan": "36", "bold": "1", "dim": "2"}
_enabled = False

Cell = Union[str, "tuple[str, str | None]"]


def setup_console(no_color: bool = False) -> None:
    global _enabled
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # never crash on characters the console can't show
        except (AttributeError, ValueError):
            pass
    _enabled = (
        not no_color
        and "NO_COLOR" not in os.environ
        and os.environ.get("TERM") != "dumb"
        and sys.stdout.isatty()
    )
    if _enabled and os.name == "nt":
        os.system("")  # turns on ANSI escape processing in the Windows console


def paint(text: str, color: str | None) -> str:
    if not _enabled or not color:
        return text
    return f"\033[{_COLORS[color]}m{text}\033[0m"


def error(message: str) -> None:
    print(paint("error: ", "red") + message, file=sys.stderr)


def warn(message: str) -> None:
    print(paint("warning: ", "yellow") + message, file=sys.stderr)


def term_width() -> int:
    return shutil.get_terminal_size((100, 24)).columns


def table(headers: Sequence[str], rows: Sequence[Sequence[Cell]], flex: int = 0) -> None:
    """Print rows as aligned columns; column `flex` is shortened to fit the terminal."""
    texts = [[c if isinstance(c, str) else c[0] for c in row] for row in rows]
    colors = [[None if isinstance(c, str) else c[1] for c in row] for row in rows]
    widths = [max([len(h)] + [len(r[i]) for r in texts]) for i, h in enumerate(headers)]
    overflow = sum(widths) + 2 * (len(widths) - 1) - (term_width() - 1)
    if overflow > 0:
        widths[flex] = max(12, widths[flex] - overflow)

    def line(cells: Sequence[str], cell_colors: Sequence[str | None]) -> str:
        parts = []
        last = len(cells) - 1
        for i, (cell, width) in enumerate(zip(cells, widths)):
            if i != last and len(cell) > width:
                cell = cell[: max(1, width - 3)] + "..."
            parts.append(paint(cell if i == last else cell.ljust(width), cell_colors[i]))
        return "  ".join(parts).rstrip()

    print(line(list(headers), ["bold"] * len(headers)))
    for cells, cell_colors in zip(texts, colors):
        print(line(cells, cell_colors))


def confirm(question: str, default: bool = True) -> bool:
    if not sys.stdin.isatty():
        print(f"{question} -> no (not running in an interactive console; pass --yes to confirm)")
        return False
    suffix = " [Y/n] " if default else " [y/N] "
    try:
        answer = input(question + suffix).strip().lower()
    except EOFError:
        return False
    if not answer:
        return default
    return answer in ("y", "yes")


def parse_selection(text: str, count: int) -> list[int]:
    """'1 3 5-7' / '1,2' / 'all' -> zero based indexes."""
    text = text.strip().lower()
    if text in ("a", "all", "*"):
        return list(range(count))
    picked: list[int] = []
    for part in re.split(r"[,\s]+", text):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise ValueError(f"not a number or range: '{part}'")
        start = int(m.group(1))
        end = int(m.group(2) or start)
        for n in range(start, end + 1):
            if not 1 <= n <= count:
                raise ValueError(f"{n} is out of range (1-{count})")
            if n - 1 not in picked:
                picked.append(n - 1)
    return picked


def human_count(n: int | None) -> str:
    if n is None:
        return "?"
    for unit, div in (("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if n >= div:
            return f"{n / div:.1f}{unit}"
    return str(n)
