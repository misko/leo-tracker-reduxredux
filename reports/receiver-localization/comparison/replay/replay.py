"""Run the released ALGO08v3 twice on one archived recording, varying only box width."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time

from summarize import BUILD


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--launcher", type=Path, required=True)
    p.add_argument("--recording", type=Path, required=True)
    p.add_argument("--archive", type=Path, required=True)
    p.add_argument("--region", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    if json.loads(subprocess.check_output([args.launcher, "--verify"]))["frozen_specification"] != BUILD:
        raise ValueError("Expected the installed, frozen ALGO08v3 release.")
    region = json.loads(args.region.read_bytes())
    if region["width_km"] != 25:
        raise ValueError("The reference offer is a 25 km square.")
    args.output.mkdir(exist_ok=False)
    env = {k:v for k,v in os.environ.items() if k not in (
        "ALGO08_REGION_FILE","ALGO08_EVALUATION_LATITUDE","ALGO08_EVALUATION_LONGITUDE","ALGO08_EXPERIMENT_CONFIG")}
    env.update(MPLCONFIGDIR=str(args.output/"mpl"),OPENBLAS_NUM_THREADS="1",MKL_NUM_THREADS="1",OMP_NUM_THREADS="1")
    for width in (25, 50):
        offer = args.output / f"w{width}.json"
        offer.write_text(json.dumps(dict(region,width_km=float(width)))+"\n")
        job = args.output / f"run{width}"
        job.mkdir()
        start = time.monotonic()
        with job.with_suffix(".out").open("w") as out, job.with_suffix(".err").open("w") as err:
            result = subprocess.run([args.launcher,"--recording",args.recording,"--archive",args.archive,
                "--region",offer,"--bulk-root",job],env=env,stdout=out,stderr=err)
        clock = dict(returncode=result.returncode,elapsed_s=time.monotonic()-start)
        (args.output/f"run{width}-clock.json").write_text(json.dumps(clock)+"\n")
        result.check_returncode()


if __name__ == "__main__":
    main()
