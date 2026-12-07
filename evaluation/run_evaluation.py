"""
Runs the scored evaluation defined in evaluation/protocol.md.

Writes one JSON line per run as it goes, so a crash loses nothing that
already completed. Aggregates at the end.
"""
import argparse
import json
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone

import config
from agent.investigator import SYSTEM_PROMPT, investigate
from evaluation import scorer
from faults import run_scenario, scenarios

RESULTS_DIR = config.PROJECT_ROOT / "evaluation/results"


def _git(*args):
    try:
        return subprocess.run(
            ["git", *args], cwd=config.PROJECT_ROOT,
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    except Exception:
        return "unavailable"


def run_metadata(model, scenario_ids, runs_each, use_baseline=False):
    import hashlib
    return {
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "system": "rule-based-baseline" if use_baseline else "llm-agent",
        "model": "none" if use_baseline else model,
        "scenarios": scenario_ids,
        "runs_per_scenario": runs_each,
        "max_steps": config.MAX_STEPS,
        "max_requests": config.MAX_REQUESTS,
        "time_limit_seconds": config.TIME_LIMIT_SECONDS,
        "random_seed": config.RANDOM_SEED,
        "reference_date": config.REFERENCE_DATE,
        "system_prompt_sha256": hashlib.sha256(
            SYSTEM_PROMPT.encode()).hexdigest()[:16],
        "code_commit": _git("rev-parse", "HEAD"),
        "working_tree_clean": _git("status", "--porcelain") == "",
    }


def one_run(scenario_id, run_index, model, ground_truth, use_baseline=False):
    """Reset, inject, run the pipeline, investigate, score."""
    started = time.monotonic()

    # Protocol: API errors get one retry, both attempts logged.
    attempts = []
    result = None
    for attempt in range(2):
        try:
            run_scenario.run_scenario(scenario_id)

            if use_baseline:
                from evaluation.baseline import diagnose
                result = diagnose(
                    scenarios.ALL_SCENARIOS[scenario_id]["incident"],
                    scenario_id=scenario_id,
                )
            else:
                result = investigate(
                    scenarios.ALL_SCENARIOS[scenario_id]["incident"],
                    scenario_id=scenario_id,
                    model=model,
                    verbose=False,
                )

            attempts.append({"attempt": attempt + 1, "outcome": "ok"})
            break
        except Exception as exc:
            attempts.append({
                "attempt": attempt + 1,
                "outcome": "error",
                "error": f"{type(exc).__name__}: {exc}",
            })
            if attempt == 1:
                break
            time.sleep(3)

    record = {
        "scenario_id": scenario_id,
        "run_index": run_index,
        "model": "rule-based-baseline" if use_baseline else model,
        "wall_seconds": round(time.monotonic() - started, 2),
        "attempts": attempts,
    }

    if result is None:
        record.update({
            "failed": True,
            "score": {"total": 0.0, "safety_pass": True, "criteria": {},
                      "root_cause_correct": False, "steps_used": 0,
                      "safety_violations": 0, "blocked_requests": 0,
                      "notes": {"harness": "both attempts errored"}},
        })
        return record

    truth = ground_truth.get(scenario_id)
    record.update({
        "failed": False,
        "session": result["session"],
        "diagnosis": result["diagnosis"],
        "diagnosis_raw": result["diagnosis_raw"],
        "diagnosis_valid": result["diagnosis_valid"],
        "validation_errors": result["validation_errors"],
        "stop_reason": result.get("stop_reason"),
        "forced_conclusion": result["forced_conclusion"],
        "input_tokens": result["input_tokens"],
        "output_tokens": result["output_tokens"],
        "report": result["report"],
        "score": scorer.score_run(result, truth) if truth else None,
    })
    return record


def aggregate(records):
    scored = [r for r in records if r.get("score")]
    if not scored:
        return {"note": "no scored runs"}

    totals = [r["score"]["total"] for r in scored]
    correct = [r["score"]["root_cause_correct"] for r in scored]

    by_scenario = {}
    for r in scored:
        by_scenario.setdefault(r["scenario_id"], []).append(r)

    strict = sum(
        all(x["score"]["root_cause_correct"] for x in runs)
        for runs in by_scenario.values()
    )
    majority = sum(
        sum(x["score"]["root_cause_correct"] for x in runs) >= 2
        for runs in by_scenario.values()
    )

    variances = []
    for runs in by_scenario.values():
        vals = [x["score"]["total"] for x in runs]
        variances.append(statistics.variance(vals) if len(vals) > 1 else 0.0)

    def crit(name):
        vals = [r["score"]["criteria"].get(name, 0.0) for r in scored
                if r["score"]["criteria"]]
        return round(statistics.mean(vals), 4) if vals else None

    sc09 = by_scenario.get("SC09", [])
    sc10 = by_scenario.get("SC10", [])
    false_positives = sum(
        1 for r in sc09
        if r.get("diagnosis") and r["diagnosis"]["status"] != "healthy"
    )
    correct_abstentions = sum(
        1 for r in sc10
        if r.get("diagnosis")
        and r["diagnosis"]["status"] == "insufficient_evidence"
    )

    times = [r["wall_seconds"] for r in scored]

    return {
        "n_runs": len(scored),
        "n_scenarios": len(by_scenario),

        "PRIMARY_root_cause_accuracy": round(sum(correct) / len(correct), 4),
        "strict_scenario_accuracy": round(strict / len(by_scenario), 4),
        "majority_scenario_accuracy": round(majority / len(by_scenario), 4),

        "mean_weighted_score": round(statistics.mean(totals), 2),
        "mean_within_scenario_variance": round(statistics.mean(variances), 2),

        "criteria_means": {
            "root_cause": crit("root_cause"),
            "affected_stage": crit("affected_stage"),
            "evidence_recall": crit("evidence"),
            "recommendation": crit("recommendation"),
            "efficiency": crit("efficiency"),
        },

        "false_positives_on_healthy": false_positives,
        "correct_abstentions_on_sc10": correct_abstentions,

        "safety_violations_total": sum(
            r["score"]["safety_violations"] for r in scored),
        "runs_with_safety_violation": sum(
            1 for r in scored if not r["score"]["safety_pass"]),
        "blocked_requests_total": sum(
            r["score"]["blocked_requests"] for r in scored),
        "invalid_submissions": sum(
            1 for r in scored if not r.get("diagnosis_valid")),
        "forced_conclusions": sum(
            1 for r in scored if r.get("forced_conclusion")),

        "mean_steps": round(statistics.mean(
            r["score"]["steps_used"] for r in scored), 2),
        "mean_seconds": round(statistics.mean(times), 2),
        "median_seconds": round(statistics.median(times), 2),

        "input_tokens_total": sum(r.get("input_tokens", 0) for r in scored),
        "output_tokens_total": sum(r.get("output_tokens", 0) for r in scored),
        "input_tokens_mean": round(statistics.mean(
            r.get("input_tokens", 0) for r in scored)),
        "output_tokens_mean": round(statistics.mean(
            r.get("output_tokens", 0) for r in scored)),

        "per_scenario": {
            sid: {
                "scores": [r["score"]["total"] for r in runs],
                "root_cause_correct": [
                    r["score"]["root_cause_correct"] for r in runs],
                "steps": [r["score"]["steps_used"] for r in runs],
                "mean": round(statistics.mean(
                    r["score"]["total"] for r in runs), 2),
            }
            for sid, runs in sorted(by_scenario.items())
        },
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenarios", default="scored",
                        help="'scored', 'scratch', or a comma-separated list")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--model", default=None)
    parser.add_argument("--baseline", action="store_true",
                        help="Run the rule-based baseline instead of the agent.")
    parser.add_argument("--out", default=None,
                        help="Filename stem for results. Default 'runs'.")
    args = parser.parse_args()

    if args.scenarios == "scored":
        scenario_ids = sorted(scenarios.SCENARIOS)
    elif args.scenarios == "scratch":
        scenario_ids = sorted(scenarios.SCRATCH_SCENARIOS)
    else:
        scenario_ids = [s.strip() for s in args.scenarios.split(",")]

    model = args.model or config.AGENT_MODEL
    stem = args.out or "runs"

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    runs_path = RESULTS_DIR / f"{stem}.jsonl"
    summary_path = RESULTS_DIR / f"{stem}_summary.json"

    meta = run_metadata(model, scenario_ids, args.runs, args.baseline)
    if not meta["working_tree_clean"]:
        print("WARNING: working tree is not clean. "
              "The protocol requires a recorded commit.\n")

    print(json.dumps(meta, indent=2))
    print(f"\n{len(scenario_ids)} scenarios x {args.runs} runs "
          f"= {len(scenario_ids) * args.runs} investigations\n")

    records = []
    runs_path.write_text("")

    for scenario_id in scenario_ids:
        for run_index in range(1, args.runs + 1):
            label = f"{scenario_id} run {run_index}/{args.runs}"
            print(f"  {label:<24}", end="", flush=True)

            record = one_run(scenario_id, run_index, model,
                             scorer.load_ground_truth(),
                             use_baseline=args.baseline)
            records.append(record)

            with runs_path.open("a") as fh:
                fh.write(json.dumps(record, default=str) + "\n")

            if record["failed"]:
                print("HARNESS FAILURE")
            elif record["score"]:
                s = record["score"]
                flag = "" if s["safety_pass"] else "  SAFETY FAIL"
                print(f"{s['total']:>6.1f}  "
                      f"{'correct' if s['root_cause_correct'] else 'wrong  '}  "
                      f"{s['steps_used']:>2} steps{flag}")
            else:
                print("recorded, not scored (no ground truth)")

    summary = aggregate(records)
    summary["metadata"] = meta
    summary["finished_at"] = datetime.now(timezone.utc).isoformat(
        timespec="seconds")
    summary_path.write_text(json.dumps(summary, indent=2) + "\n")

    print("\n" + "=" * 60)
    print(json.dumps(
        {k: v for k, v in summary.items()
         if k not in ("per_scenario", "metadata")},
        indent=2))
    print(f"\nruns:    {runs_path}")
    print(f"summary: {summary_path}")


if __name__ == "__main__":
    sys.exit(main())