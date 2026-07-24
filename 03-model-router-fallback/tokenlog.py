"""Brain-local token log — an append-only markdown table at <brain>/.fridaios/token-log.md."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

_HEADER = "| ts | model | tin | tout | tags | notes |\n|---|---|---|---|---|---|\n"


def append(brain: Path, *, model: str, tokens_in: int, tokens_out: int,
           tags: list[str], notes: str) -> None:
    p = Path(brain) / ".fridaios" / "token-log.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        p.write_text(_HEADER, encoding="utf-8")
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    row = f"| {ts} | {model} | {tokens_in} | {tokens_out} | {' '.join(tags)} | {notes} |\n"
    with p.open("a", encoding="utf-8") as f:
        f.write(row)
