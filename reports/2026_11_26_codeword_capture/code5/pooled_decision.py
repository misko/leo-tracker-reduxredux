"""Apply the frozen primary-group acceptance rules to a completed per-capture search."""

import argparse
import json
from pathlib import Path


def supported(row):
    fits = [row[key] for key in ("all_words_equal_weight", "all_words_sync_weight")]
    if min(row["early"]["epochs"], row["late"]["epochs"]) < 8:
        return False
    return (
        all(x["early_held"] == 4 and x["late_held"] == 4 for x in fits)
        and len({x[k] for x in fits for k in ("early_number", "late_number")}) == 1
    )


def assess(report):
    group = report.get("groups", {}).get("all", {})
    if "correct" not in group:
        return {"status": "abstain", "reason": "no supported timing track", "number": None}
    row = group["correct"]
    controls = [k for k, v in group.items() if k != "correct" and supported(v)]
    reasons = []
    if not supported(row):
        reasons.append("primary half-word and held-marker criteria unmet")
    if controls:
        reasons.append("a freely fitted control qualifies")
    return {
        "status": "abstain" if reasons else "conditional_rf_candidate",
        "number": None if reasons else row["all_words_equal_weight"]["early_number"],
        "reasons": reasons,
        "qualified_controls": controls,
        "primary_fits": {k: row[k] for k in ("all_words_equal_weight", "all_words_sync_weight")},
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument(
        "--sync-failure",
        action="store_true",
        help="reproduce an abstention from the sync-seed receipt",
    )
    args = p.parse_args()
    source = json.loads(args.input.read_text())
    if args.sync_failure:
        from pooled_id import timing_track

        try:
            timing_track(source["sample_cfo_joint"], source["samples"])
        except ValueError as error:
            result = {
                "status": "abstain",
                "number": None,
                "all_sync_seeds": len(source["sample_cfo_joint"]),
                "source_sha256": source["sha256"],
                "reason": str(error),
            }
        else:
            p.error("a supported track exists; evaluate the frozen estimator")
    else:
        result = assess(source)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
