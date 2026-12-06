"""Score two frozen ALGO08v3 publications after the receiver and solver have exited."""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import subprocess

CASE = "DS30-0016"
RAW = "sha256:64e945e9717c2612fdb3118d7b65c713076a1b56f5de49f8fdf291a3220fc252"
RAW_BY_CASE = {CASE: RAW, "DS30-0107":"sha256:fb9fcc8e0670737cbe1fc5f794a99b6790dc2840d9d652b8587208ab536ebcf7"}
BUILD = "sha256:6cdbac1e8496bfeaf8f3eefb90c936c65829629cc42d04b4a9bab7c6e97cf50f"
REFERENCE = "b231f57109fb8e8479b0b121ac8638e8685054cd:reports/2026_11_21_ds30_full/reference-audit.json"


def read(path):
    return json.loads(path.read_bytes())


def truth_position(repo, case=CASE):
    data = json.loads(subprocess.check_output(["git", "-C", repo, "show", REFERENCE]))
    row, = [r["reference"] for r in data["cases"] if r["dataset_label"] == case]
    return row["latitude_deg"], row["longitude_deg"]


def distance_km(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    h = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 2 * 6371.0088 * math.asin(math.sqrt(h))


def single_file(root, name):
    path, = root.glob("**/" + name)
    return path


def score(root, reference, case=CASE):
    rows = []
    identities = []
    for width in (25, 50):
        job = root / f"run{width}"
        release = read(job / "algo08v3-release.json")
        final = read(single_file(job, "terminal.json"))
        acquisition_path = single_file(job, "detections.json")
        acquisition = read(acquisition_path)
        iq = acquisition["source"]
        out = read(root / f"run{width}.out")
        clock = read(root / f"run{width}-clock.json")
        offer = read(root / f"w{width}.json")
        assert release["frozen_specification"] == BUILD and release["decision"] in ("complete","withheld")
        assert iq["raw_recording_authority_digest"] == RAW_BY_CASE[case] and clock["returncode"] == 0
        assert offer["width_km"] == final["region"]["width_km"] == width
        assert offer["center"] == final["region"]["center"]
        complete = release["decision"] == "complete"
        endpoints = ()
        if complete:
            manifest = read(single_file(job, "manifest.json"))
            grid = read(single_file(job, "position-grid.json"))["document"]
            assert grid["box_width_km"] == width and grid["region_center"] == offer["center"]
            endpoints = tuple(tuple(final["arms"][arm]["latlon"]) for arm in ("c0","fitted_c"))
        else:
            assert final["decision"]=="withheld"
        identities.append((offer["center"], offer.get("screen_center"),
                           sha256(acquisition_path.read_bytes()).hexdigest(),
                           endpoints))
        deliveries = acquisition["delivery_clocks"]
        arms = {}
        for arm, value in (final["arms"].items() if complete else ()):
            entries = manifest["arms"][arm]
            arms[arm] = dict(error_km=distance_km(value["latlon"], reference),
                terminal_rf_rms_hz=value["rf_rms_hz"], assigned_residual_rms_hz=entries["residual_rms_hz"],
                observations=entries["associated_points"], tracks=entries["tracks"], satellites=entries["satellites"],
                owners_sha256=entries["owner_sha256"])
        rows.append(dict(width_km=width, half_width_km=width/2, center_error_km=distance_km(offer["center"], reference),
            launcher_seconds=clock["elapsed_s"], received_windows=out["window_count"],
            valid_windows=out["counts"]["processed"], probes=len(iq["probes"]), probe_ms=iq["probe_ms"],
            decision=release["decision"], reason=final.get("reason"),
            glrt_points=len(read(next((job/"fast-scan-reports").glob("*.json")))["points"]), sample_rate_hz=iq["sample_rate_hz"],
            delivery_span_s=(deliveries[-1]["realtime_ns"]-deliveries[0]["realtime_ns"])/1e9,
            first_delivery_utc_ns=deliveries[0]["realtime_ns"], grid_points=grid["evaluated_points"] if complete else None,
            arms=arms))
    assert identities[0][:3] == identities[1][:3]
    return dict(case=case,reference=REFERENCE,build=BUILD,raw_authority=RAW_BY_CASE[case],
                packet_sha256=identities[0][2],
                identical_positions=identities[0][3]==identities[1][3] if all(i[3] for i in identities) else None,runs=rows)


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runs",type=Path,required=True)
    p.add_argument("--case",choices=RAW_BY_CASE,default=CASE)
    p.add_argument("--repo",type=Path,default=Path.cwd())
    p.add_argument("--output",type=Path,required=True)
    opt=p.parse_args()
    opt.output.write_text(json.dumps(score(opt.runs,truth_position(opt.repo,opt.case),opt.case),indent=2)+"\n")
