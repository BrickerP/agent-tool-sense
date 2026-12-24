"""Protocol validation and cryptographic locking (mirroring agent-stack-index charter)."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from .config import load_arms, load_experiment, load_models, load_release, load_scenarios_config

REQUIRED_SECTIONS = (
    "Direction",
    "Goal",
    "Hypotheses",
    "Design",
    "Controls",
    "Sample size",
    "Analysis",
    "Validity checks",
    "Engineering benefit",
    "Report",
    "Deviations",
)


class ProtocolLockError(RuntimeError):
    """Raised when a confirmatory protocol lock is missing or tampered with."""


@dataclass(frozen=True)
class ProtocolStatus:
    release_id: str
    valid: bool
    errors: tuple[str, ...]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _protocol_body_before_deviations(text: str) -> str:
    marker = re.search(r"^##\s+Deviations\b", text, flags=re.M)
    if not marker:
        return text.strip()
    return text[: marker.start()].strip()


def validate_protocol(root: Path, release_id: str) -> ProtocolStatus:
    errors: list[str] = []
    try:
        rel = load_release(root, release_id)
    except Exception as exc:
        return ProtocolStatus(release_id=release_id, valid=False, errors=(f"release.toml error: {exc}",))

    proto_path = root / rel.protocol
    if not proto_path.exists():
        errors.append(f"Missing protocol file: {rel.protocol}")
        return ProtocolStatus(release_id=release_id, valid=False, errors=tuple(errors))

    text = proto_path.read_text(encoding="utf-8")
    body = _protocol_body_before_deviations(text)
    if re.search(r"\bTODO\b|\bTBD\b", body):
        errors.append("Protocol contains TODO/TBD placeholder above ## Deviations")

    headings = {m.group(1).strip(): m.end() for m in re.finditer(r"^##\s+(.+)$", text, flags=re.M)}
    for sec in REQUIRED_SECTIONS:
        if sec not in headings:
            errors.append(f"Protocol missing required section: ## {sec}")

    # Validate referenced configs
    try:
        load_models(root)
        load_arms(root)
        load_scenarios_config(root)
        for exp_id in rel.experiments:
            load_experiment(root, exp_id)
    except Exception as exc:
        errors.append(f"Config validation failed: {exc}")

    return ProtocolStatus(release_id=release_id, valid=not errors, errors=tuple(errors))


def _compute_lock_payload(root: Path, release_id: str) -> dict[str, Any]:
    rel = load_release(root, release_id)
    proto_text = (root / rel.protocol).read_text(encoding="utf-8")
    body = _protocol_body_before_deviations(proto_text)

    tracked_files = [
        "prompts/arms.toml",
        "tasks/scenarios.toml",
        f"releases/{release_id}/release.toml",
    ] + [f"experiments/{exp_id}.toml" for exp_id in rel.experiments]

    file_hashes = {
        rel_path: _sha256_bytes((root / rel_path).read_bytes())
        for rel_path in sorted(tracked_files)
    }
    combined = _sha256_bytes(
        json.dumps({"body": body, "files": file_hashes}, sort_keys=True).encode("utf-8")
    )
    return {
        "release_id": release_id,
        "protocol": rel.protocol,
        "protocol_body_sha256": _sha256_bytes(body.encode("utf-8")),
        "files_sha256": file_hashes,
        "lock_sha256": combined,
    }


def lock_path_for(root: Path, release_id: str) -> Path:
    return root / f"protocols/{release_id}.lock.json"


def lock_protocol(root: Path, release_id: str) -> dict[str, Any]:
    status = validate_protocol(root, release_id)
    if not status.valid:
        raise ProtocolLockError(f"Cannot lock invalid protocol {release_id}: {'; '.join(status.errors)}")
    payload = _compute_lock_payload(root, release_id)
    lp = lock_path_for(root, release_id)
    lp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return payload


def verify_lock(root: Path, release_id: str) -> dict[str, Any]:
    lp = lock_path_for(root, release_id)
    if not lp.exists():
        raise ProtocolLockError(f"Missing protocol lock {lp}; run `ats lock {release_id}` first.")
    saved = json.loads(lp.read_text(encoding="utf-8"))
    current = _compute_lock_payload(root, release_id)
    if saved.get("lock_sha256") != current["lock_sha256"]:
        raise ProtocolLockError(
            f"Protocol lock mismatch for {release_id}: expected {saved.get('lock_sha256')}, got {current['lock_sha256']}"
        )
    return saved
