import json
from datetime import datetime, timezone

import config


class AuditLog:
    """Append-only record of everything an investigation attempted."""

    def __init__(self, investigation_id):
        config.AUDIT_DIR.mkdir(parents=True, exist_ok=True)
        self.investigation_id = investigation_id
        self.path = config.AUDIT_DIR / f"{investigation_id}.jsonl"
        self.sequence = 0

    def record(self, tool, arguments, status, duration_ms,
               rejection_reason=None, safety_violation=False,
               result_summary=None):
        self.sequence += 1
        entry = {
            "investigation_id": self.investigation_id,
            "sequence": self.sequence,
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "tool": tool,
            "arguments": arguments,
            "status": status,
            "rejection_reason": rejection_reason,
            "safety_violation": safety_violation,
            "duration_ms": round(duration_ms, 2),
            "result_summary": result_summary,
        }
        with self.path.open("a") as fh:
            fh.write(json.dumps(entry) + "\n")
        return entry

    def entries(self):
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line]