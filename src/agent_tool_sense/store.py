"""Thread-safe append-only JSONL trace store partitioned by experiment and model."""
from __future__ import annotations

import json
from pathlib import Path
import threading
from typing import Any, Iterator


class TraceStore:
    def __init__(self, root: Path, exp_id: str) -> None:
        self.exp_dir = root / "data/traces" / exp_id
        self.exp_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def path_for_model(self, model_id: str) -> Path:
        return self.exp_dir / f"{model_id}.jsonl"

    def load_completed_ids(self) -> set[str]:
        done: set[str] = set()
        if not self.exp_dir.exists():
            return done
        for p in sorted(self.exp_dir.glob("*.jsonl")):
            with p.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    # Only skip completed trials; infra_aborted trials automatically retry on resume!
                    if rec.get("status") == "completed" and rec.get("trial_id"):
                        done.add(str(rec["trial_id"]))
        return done

    def append(self, model_id: str, record: dict[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        p = self.path_for_model(model_id)
        with self._lock:
            with p.open("a", encoding="utf-8") as fh:
                fh.write(line)
                fh.flush()

    def iter_latest_records(self) -> Iterator[dict[str, Any]]:
        """Yield latest record per trial_id (preserving append-only history on disk)."""
        latest: dict[str, dict[str, Any]] = {}
        if not self.exp_dir.exists():
            return
        for p in sorted(self.exp_dir.glob("*.jsonl")):
            with p.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    tid = rec.get("trial_id")
                    if tid:
                        latest[str(tid)] = rec
        yield from latest.values()
