"""
Recovering tabular season statistics from PDF box scores.

From my Data Science & AI certification capstone (2024): the only complete
historical source for the target league's advanced statistics was a set of
per-season PDFs. `pdfplumber` extracts them, but not cleanly — and the
mis-extraction is silent, which is the dangerous part.

The failure mode: when a PDF table's rows are visually tight, `extract_table`
merges several logical rows into one cell and joins them with newlines. The
result is a DataFrame of the right *shape* with several players' seasons
crushed into single rows. Nothing raises, `df.head()` looks plausible, and the
error only shows up much later as impossible statistics.

`expand_rows` reverses that merge. `parse_season_pdf` and `load_seasons` wrap
it into the per-season ingest.
"""

from __future__ import annotations

import os
import re
from typing import Iterator

import pandas as pd

try:
    import pdfplumber
except ImportError:  # pragma: no cover - exercised only without the extra
    pdfplumber = None


def expand_rows(df: pd.DataFrame, separator: str = "\n") -> pd.DataFrame:
    """Split newline-merged cells back into one row per logical record.

    Every column of a merged row carries the same number of newline-separated
    parts, so the row expands to that many rows. Columns with fewer parts are
    padded — a genuinely empty cell in an otherwise populated row is normal
    (not every player records a triple-double) and must not shift the
    remaining values up.
    """
    frame = df.fillna("").astype(str)

    max_parts = 1
    for column in frame.columns:
        longest = frame[column].apply(lambda v: len(v.split(separator))).max()
        max_parts = max(max_parts, int(longest))

    if max_parts == 1:
        return frame.reset_index(drop=True)

    expanded: list[list[str]] = []
    for _, row in frame.iterrows():
        parts = [str(value).split(separator) for value in row]
        parts = [p + [""] * (max_parts - len(p)) for p in parts]

        for i in range(max_parts):
            new_row = [p[i].strip() for p in parts]
            # Expansion pads to the widest cell, so most rows emit blanks at
            # the tail. Dropping them here is what keeps the row count honest.
            if any(value for value in new_row):
                expanded.append(new_row)

    return pd.DataFrame(expanded, columns=frame.columns).reset_index(drop=True)


def parse_season_pdf(path: str) -> pd.DataFrame:
    """Extract and repair every table in one season's PDF."""
    if pdfplumber is None:
        raise ImportError("pdfplumber is required to parse PDFs")

    tables: list[pd.DataFrame] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            table = page.extract_table()
            if not table:
                continue
            rows = [row for row in table if any(row)]
            if len(rows) < 2:
                continue
            tables.append(pd.DataFrame(rows[1:], columns=rows[0]))

    if not tables:
        return pd.DataFrame()
    return expand_rows(pd.concat(tables, ignore_index=True))


def load_seasons(directory: str, pattern: str = r"Stats_(\d{4})\.pdf$"
                 ) -> Iterator[tuple[int, pd.DataFrame]]:
    """Yield `(season, frame)` for each season PDF found in `directory`.

    Season is taken from the filename and stamped onto the frame, because it is
    the one column the tables themselves never carry — and without it the
    seasons become indistinguishable the moment they are concatenated.
    """
    matcher = re.compile(pattern)
    for filename in sorted(os.listdir(directory)):
        match = matcher.search(filename)
        if not match:
            continue
        season = int(match.group(1))
        frame = parse_season_pdf(os.path.join(directory, filename))
        if frame.empty:
            continue
        frame["season"] = season
        yield season, frame


def _demo() -> None:
    """Show the repair on a table with the merge defect, without needing a PDF."""
    merged = pd.DataFrame(
        {
            "Player": ["A. Guard\nB. Forward\nC. Centre", "D. Wing"],
            "GP": ["28\n30\n19", "24"],
            "PER": ["14.2\n17.9\n9.4", "11.1"],
            "Trip Dub": ["1\n\n", ""],
        }
    )
    print("as extracted (2 rows, 4 players):")
    print(merged.to_string(index=False))
    print("\nafter expand_rows:")
    print(expand_rows(merged).to_string(index=False))


if __name__ == "__main__":
    _demo()
