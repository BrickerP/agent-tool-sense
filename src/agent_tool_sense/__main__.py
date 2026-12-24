"""Command-line entry point for Agent Tool Sense (`python3 -m agent_tool_sense`)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .field import DEFAULT_OPENCODE_DB, extract_field_telemetry
from .opencode_probe import run_opencode_probe
from .plan import build_plan
from .protocol import lock_protocol, validate_protocol, verify_lock
from .release import build_release
from .runner import doctor_models, run_experiment
from .site import build_site


def _default_root() -> Path:
    return Path(__file__).resolve().parents[2]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ats", description="Agent Tool Sense CLI")
    parser.add_argument("--root", type=Path, default=_default_root())
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_val = sub.add_parser("validate", help="Validate configs and protocol")
    p_val.add_argument("--release", default="2026-12")

    p_lock = sub.add_parser("lock", help="Freeze confirmatory protocol SHA-256 lock")
    p_lock.add_argument("release_id")

    p_vlock = sub.add_parser("verify-lock", help="Verify confirmatory protocol lock")
    p_vlock.add_argument("release_id")

    p_field = sub.add_parser("field-extract", help="Extract anonymized Part 1 CLI command distribution")
    p_field.add_argument("--db", type=Path, default=DEFAULT_OPENCODE_DB)
    p_field.add_argument("--out", type=Path, default=None)

    p_doc = sub.add_parser("doctor", help="1-call live tool-calling smoke probe on enabled models")
    p_doc.add_argument("--model", action="append", default=[])

    p_plan = sub.add_parser("plan", help="Show trial counts for an experiment without executing")
    p_plan.add_argument("experiment_id")
    p_plan.add_argument("--shard", default=None)

    p_run = sub.add_parser("run", help="Run or resume a benchmark experiment with AIMD TPM throttling")
    p_run.add_argument("experiment_id")
    p_run.add_argument("--shard", default=None)
    p_run.add_argument("--workers", type=int, default=9)
    p_run.add_argument("--model", action="append", default=[])
    p_run.add_argument("--scenario", action="append", default=[])
    p_run.add_argument("--max-repeats", type=int, default=None)
    p_run.add_argument("--max-trials", type=int, default=None)

    p_oc = sub.add_parser("opencode-probe", help="Run real headless OpenCode CLI cross-check")
    p_oc.add_argument("experiment_id", nargs="?", default="2026-12-opencode")
    p_oc.add_argument("--max-trials", type=int, default=None)
    p_oc.add_argument("--workers", type=int, default=3)

    p_rel = sub.add_parser("release", help="Generate derived release artifacts")
    p_rel.add_argument("release_id")
    p_rel.add_argument("--check", action="store_true")

    p_site = sub.add_parser("site", help="Build static GitHub Pages HTML site")
    p_site.add_argument("--release", default="2026-12")
    p_site.add_argument("--out", type=Path, default=None)

    args = parser.parse_args(argv)
    root: Path = args.root.resolve()

    if args.cmd == "validate":
        st = validate_protocol(root, args.release)
        if not st.valid:
            for e in st.errors:
                print(f"ERROR: {e}", file=sys.stderr)
            return 1
        print(f"OK: protocol and configs valid for release {args.release}")
        return 0

    if args.cmd == "lock":
        payload = lock_protocol(root, args.release_id)
        print(json.dumps(payload, indent=2))
        return 0

    if args.cmd == "verify-lock":
        payload = verify_lock(root, args.release_id)
        print(f"OK: lock verified ({payload['lock_sha256'][:16]}...)")
        return 0

    if args.cmd == "field-extract":
        out_path = args.out or (root / "data/field/2026-12.json")
        payload = extract_field_telemetry(args.db)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        v2 = payload["strata"]["v2"]
        pooled = payload["strata"]["pooled"]
        print(
            f"Wrote {out_path} | v2: {v2['timed_shell_calls']:,} shell calls ({v2['total_shell_wait_hours']:.2f}h, "
            f"sleep={v2['patterns']['contains_sleep']['wait_share']*100:.1f}%) | "
            f"pooled: {pooled['timed_shell_calls']:,} calls ({pooled['total_shell_wait_hours']:.2f}h)"
        )
        return 0

    if args.cmd == "doctor":
        res = doctor_models(root, set(args.model) if args.model else None)
        print(json.dumps(res, indent=2))
        return 0 if all(r.get("ok") for r in res) else 1

    if args.cmd == "plan":
        trials = build_plan(root, args.experiment_id, shard=args.shard)
        print(f"{args.experiment_id}: {len(trials)} planned trials (shard={args.shard or 'all'})")
        return 0

    if args.cmd == "run":
        summary = run_experiment(
            root,
            args.experiment_id,
            shard=args.shard,
            max_workers=args.workers,
            only_models=set(args.model) if args.model else None,
            only_scenarios=set(args.scenario) if args.scenario else None,
            max_repeats=args.max_repeats,
            max_trials=args.max_trials,
        )
        print(json.dumps(summary.__dict__, indent=2))
        return 0

    if args.cmd == "opencode-probe":
        out = run_opencode_probe(root, args.experiment_id, max_trials=args.max_trials, max_workers=args.workers)
        print(json.dumps(out, indent=2))
        return 0

    if args.cmd == "release":
        build_release(root, args.release_id, check=args.check)
        print(f"OK: release {args.release_id} {'verified' if args.check else 'generated'}")
        return 0

    if args.cmd == "site":
        out_dir = args.out or (root / "_site")
        idx = build_site(root, args.release, out_dir)
        print(f"Built {idx}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
