"""Publication identity and expected files for per-clock rooftop ground tracks."""

import re

from leo.contracts.digests import canonical_digest

MANIFEST = "full/ground-tracks.json"
SUPPLEMENT_SCHEMA = "leo.rooftop-ground-track-supplement/v1"
MAPPED = {"id_confirmed", "position_candidate"}
_ASSET = re.compile(
    r"full/(?:ground-tracks\.json|clock-\d+-ground-track(?:\.json|-(?:global|local)\.png))"
)


def is_map_file(name):
    return bool(_ASSET.fullmatch(name))


def filenames(clock):
    if type(clock) is not int or clock < 1:
        raise ValueError("Invalid ground-track clock number")
    stem = f"clock-{clock:02d}-ground-track"
    return dict(json=stem + ".json", global_png=stem + "-global.png", local_png=stem + "-local.png")


def parent_seal_hash(seal):
    return canonical_digest(seal).removeprefix("sha256:")


def verify_binding(burst, seal, bundle):
    if (
        not isinstance(bundle, dict)
        or bundle.get("schema") != SUPPLEMENT_SCHEMA
        or bundle.get("recording") != burst
        or bundle.get("summary_sha256") != seal["summary.json"]
        or bundle.get("parent_seal_sha256") != parent_seal_hash(seal)
    ):
        raise ValueError("Ground-track supplement differs from its sealed parent report")


def required_files(burst, clocks, manifest):
    """Compute the exact map files from the sealed clock roster and published outcomes."""
    numbers = [c["clock"] for c in clocks]
    if (
        manifest["schema"] != "leo.rooftop-ground-tracks/v1"
        or manifest["recording"] != burst
        or manifest["algorithm_name"] != "FULLSAMP05"
        or manifest["status"] != ("analyzed" if numbers else "no_clock")
        or [row["clock"] for row in manifest["clocks"]] != numbers
        or len(set(numbers)) != len(numbers)
    ):
        raise ValueError("Ground-track manifest differs from the acquired clocks")
    needed = {MANIFEST}
    for row in manifest["clocks"]:
        names = filenames(row["clock"])
        if row["status"] in MAPPED:
            keys = names.keys()
        elif row["status"] == "unavailable" and not {"global_png", "local_png"} & row.keys():
            keys = ("json",)
        else:
            raise ValueError("Unexpected ground-track status or map links")
        for key in keys:
            if row.get(key) != names[key]:
                raise ValueError("Missing or unexpected ground-track file in manifest")
            needed.add("full/" + names[key])
    return needed
