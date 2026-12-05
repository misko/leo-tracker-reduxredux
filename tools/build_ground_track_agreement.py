"""Regenerate the frozen November 2026 historical TLE agreement calibration."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

import numpy as np

from leo.operations.tle_archive import TleArchiveReader
from leo.sky.propagation import parse_element_sets
from tools.rooftop_burst_replay.ground_track import geodetic
from tools.rooftop_burst_replay.tle_agreement import DATA, HOUR_NS, META, SCHEMA

SECOND_NS = 1_000_000_000
DAY_NS = 24 * HOUR_NS
CUTOFF = int(datetime(2026, 11, 30, tzinfo=UTC).timestamp()) * SECOND_NS
DTYPES = {
    "norad": "i4",
    "time_s": "i8",
    "lead_h": "f4",
    "inc_deg": "f4",
    "alt_m": "f4",
    "abs_lat_deg": "f4",
    "distance_m": "f4",
}


def geometry(old_xyz, new_xyz):
    # Subpoint separation at one instant is invariant to the common Earth z rotation.
    old = geodetic(np.asarray(old_xyz) * 1000)
    new = geodetic(np.asarray(new_xyz) * 1000)
    lat0, lon0 = np.radians(old[:, :2]).T
    lat1, lon1 = np.radians(new[:, :2]).T
    hav = (
        np.sin((lat0 - lat1) / 2) ** 2
        + np.cos(lat0) * np.cos(lat1) * np.sin((lon0 - lon1) / 2) ** 2
    )
    return old, 2 * 6371008.8 * np.arcsin(np.sqrt(np.clip(hav, 0.0, 1.0)))


def _records(reader, ref):
    catalogue = parse_element_sets(reader.read(ref))
    return {
        n: (name, sat, epoch)
        for name, n, sat, epoch in zip(
            catalogue.names,
            catalogue.satellite_numbers,
            catalogue.satellites,
            catalogue.element_epoch_utc_ns(),
            strict=True,
        )
        if name.startswith("STARLINK-")
        and name[9:].isdigit()
        and (n % 4 == 0 or sat.inclo >= np.radians(65))
    }


def build(reader, output):
    refs = [s for s in reader.list_snapshots("space-track") if s.collected_utc_ns < CUTOFF]
    records = lru_cache(maxsize=4)(lambda s: _records(reader, s))

    def before(epoch):
        r = max((s for s in refs if s.collected_utc_ns < epoch), key=lambda s: s.collected_utc_ns)
        if epoch - r.collected_utc_ns > 12 * HOUR_NS:
            raise ValueError(f"No recent archived catalog for {epoch}")
        return r

    used, values = {}, {name: [] for name in DTYPES}
    base = int(datetime(2026, 11, 1, 12, tzinfo=UTC).timestamp()) * SECOND_NS
    for offset in range(0, 25, 3):
        start = base + offset * DAY_NS
        old = before(start)
        a = records(old)
        for hours in (12, 24, 48, 72):
            new = before(start + hours * HOUR_NS)
            if old.sha256 == new.sha256:
                continue
            b = records(new)
            used[old.sha256] = old
            used[new.sha256] = new
            pair = []
            for n in sorted(a.keys() & b.keys()):
                name, earlier, epoch = a[n]
                newname, later, new_epoch = b[n]
                if (
                    name != newname
                    or not epoch <= old.collected_utc_ns
                    or not epoch < new_epoch <= new.collected_utc_ns
                ):
                    continue
                key = f"{n}/{old.sha256}/{new.sha256}".encode()
                fraction = int.from_bytes(hashlib.sha256(key).digest()[:4], "big") / 2**32 - 0.5
                period_s = 60 * 2 * np.pi / later.no_kozai
                t = new_epoch + int(SECOND_NS * period_s * fraction)
                if (
                    not old.collected_utc_ns < t <= new.collected_utc_ns
                    or not 0 < t - epoch <= 72 * HOUR_NS
                ):
                    continue
                days, remainder = divmod(t, DAY_NS)
                args = (2440587.5 + days, remainder / DAY_NS)
                err0, pos0, _ = earlier.sgp4(*args)
                err1, pos1, _ = later.sgp4(*args)
                if err0 == err1 == 0:
                    pair.append(
                        (n, t, (t - epoch) / HOUR_NS, np.degrees(earlier.inclo), pos0, pos1)
                    )
            if not pair:
                continue
            n, t, age, inc, p0, p1 = zip(*pair, strict=True)
            geo, sep = geometry(p0, p1)
            keep = (geo[:, 2] > 120000) & (geo[:, 2] < 2000000) & np.isfinite(sep)
            for name, x in zip(
                DTYPES,
                (n, np.asarray(t) // SECOND_NS, age, inc, geo[:, 2], abs(geo[:, 0]), sep),
                strict=True,
            ):
                values[name].append(np.asarray(x)[keep])
    arrays = {name: np.concatenate(parts).astype(DTYPES[name]) for name, parts in values.items()}
    output.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output / DATA, **arrays)
    provenance = {
        "schema": SCHEMA,
        "cutoff_utc_ns": CUTOFF,
        "data_sha256": hashlib.sha256((output / DATA).read_bytes()).hexdigest(),
        "comparisons": len(arrays["norad"]),
        "unique_spacecraft": len(np.unique(arrays["norad"])),
        "catalogs": [
            dict(provider=r.provider, collected_utc_ns=r.collected_utc_ns, sha256=r.sha256)
            for r in sorted(used.values())
        ],
        "method": (
            "Distinct historical Space-Track element epochs for one STARLINK name and NORAD. "
            "Earlier TLE was archived before the comparison instant. Propagate both with "
            "SGP4 at that instant, deterministic uniform phase within half an orbit of the "
            "newer element epoch. Great-circle horizontal separation on mean Earth radius "
            "6371008.8 m using WGS84 geodetic subpoints. Target excluded; one comparison per "
            "matched peer. The newer TLE is an orbital estimate from the same provider. It "
            "is not independent position truth."
        ),
        "sampling": (
            "Base catalogs preceding November 1, 4, 7, 10, 13, 16, 19, 22 and 25 at noon "
            "UTC. Match catalogs preceding 12, 24, 48 and 72 h later. Use all numeric "
            "Starlink spacecraft of inclination >=65 degrees and one quarter of the "
            "remainder (NORAD mod 4 = 0). Earlier age <=72 h, height 120–2000 km."
        ),
    }
    (output / META).write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n")
    return provenance


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = build(TleArchiveReader(args.archive), args.output)
    print(f"{result['comparisons']} comparisons of {result['unique_spacecraft']} spacecraft")
