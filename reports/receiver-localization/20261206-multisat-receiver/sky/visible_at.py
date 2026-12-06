"""List the TLEs geometrically visible at one simulated receiver and observation."""
import argparse
import csv
import gzip
from pathlib import Path
import sys

import numpy as np

OUT = Path(__file__).resolve().parent


def main(case, observation, repeat, elements_dir):
    suffix = f"-{repeat}" if repeat else ""
    with (OUT / f"emissions{suffix}.csv").open() as f:
        row = next(r for r in csv.DictReader(f)
                   if int(r["case"]) == case and int(r["observation"]) == observation)
    with np.load(OUT / f"visibility{suffix}.npz") as roster:
        index = 16 * case + observation - 1
        lo, hi = roster["offsets"][index:index+2]
        numbers = set(roster["norad"][lo:hi].tolist())
    writer = csv.writer(sys.stdout)
    elements = elements_dir / f"visible-elements{suffix}.csv.gz"
    if not elements.is_file():
        writer.writerow(["norad", "emitter"])
        for norad in sorted(numbers):
            writer.writerow([norad, int(norad == int(row["chosen_norad"]))])
        return
    writer.writerow(["norad", "name", "emitter", "line1", "line2"])
    with gzip.open(elements, "rt", newline="") as f:
        for element in csv.DictReader(f):
            norad = int(element["norad"])
            if element["catalog_digest"] == row["catalog_digest"] and norad in numbers:
                writer.writerow([norad,element["name"],int(norad==int(row["chosen_norad"])),
                                 element["line1"],element["line2"]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=int, choices=range(256), required=True, metavar="0..255")
    parser.add_argument("--observation", type=int, choices=range(1,17), required=True, metavar="1..16")
    parser.add_argument("--repeat", type=int, choices=range(8), default=0, metavar="0..7")
    parser.add_argument("--elements-dir", type=Path, default=OUT,
                        help="Optional directory of locally archived visible-elements CSVs")
    arguments = parser.parse_args()
    main(arguments.case, arguments.observation, arguments.repeat, arguments.elements_dir)
