"""Accumulate and report per-run cost + latency."""

from dataclasses import dataclass, field


@dataclass
class CostEntry:
    video_id: str
    model: str
    apify_usd: float = 0.0
    gemini_usd: float = 0.0
    embedding_usd: float = 0.0
    other_usd: float = 0.0
    latency_ms: int = 0
    error: str | None = None

    @property
    def total_usd(self) -> float:
        return self.apify_usd + self.gemini_usd + self.embedding_usd + self.other_usd


@dataclass
class CostTracker:
    entries: list[CostEntry] = field(default_factory=list)

    def add(self, entry: CostEntry) -> None:
        self.entries.append(entry)

    def summary(self) -> dict:
        successful = [e for e in self.entries if not e.error]
        failed = [e for e in self.entries if e.error]
        latencies = [e.latency_ms for e in successful]
        return {
            "total_runs": len(self.entries),
            "successful": len(successful),
            "failed": len(failed),
            "total_cost_usd": round(sum(e.total_usd for e in self.entries), 5),
            "avg_cost_usd": round(
                sum(e.total_usd for e in successful) / max(len(successful), 1), 5
            ),
            "p50_latency_ms": sorted(latencies)[len(latencies) // 2] if latencies else 0,
            "p95_latency_ms": sorted(latencies)[int(len(latencies) * 0.95)] if latencies else 0,
        }

    def to_csv_rows(self) -> list[dict]:
        return [
            {
                "video_id": e.video_id,
                "model": e.model,
                "apify_usd": e.apify_usd,
                "gemini_usd": e.gemini_usd,
                "embedding_usd": e.embedding_usd,
                "total_usd": round(e.total_usd, 5),
                "latency_ms": e.latency_ms,
                "error": e.error or "",
            }
            for e in self.entries
        ]
