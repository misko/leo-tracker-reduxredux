"""Read the sealed one-second line-of-sight products for scan detail and bounded CSV exports."""

import csv
import hashlib
import io
import json

from leo.contracts import rooftop_los_metrics as contract

JSON_PATH = contract.MANIFEST
CSV_PATH = contract.CSV
FILES = {
    JSON_PATH: "Line-of-sight motion measurements and provenance",
    CSV_PATH: "Line-of-sight motion metrics by clock (CSV)",
    "full/los-carrier.png": "Carrier offsets and calibrated line-of-sight velocity",
    "full/los-acceleration.png": "Line-of-sight acceleration within the recording",
    "full/los-velocity-change.png": "Line-of-sight velocity change between sightings",
    "full/los-disagreement.png": "Disagreement among line-of-sight estimates",
}


def assets(burst, seal, bundle):
    if bundle is not None:
        contract.validate_bundle(bundle, burst, seal)
        digests = bundle["assets"]
    elif FILES.keys() & seal.keys():
        if not FILES.keys() <= seal.keys():
            raise ValueError("Incomplete line-of-sight publication")
        digests = seal
    else:
        return {}
    return {
        path: dict(
            name=path.replace("/", "--"),
            path=path,
            label=FILES[path],
            kind=path.rsplit(".", 1)[1],
            sha256=digests[path],
            **({"supplement": contract.DIRECTORY} if bundle is not None else {}),
        )
        for path in contract.ASSETS
    }


def verified(read, assets, path):
    asset = assets[path]
    raw = read(asset).read_bytes()
    if hashlib.sha256(raw).hexdigest() != asset["sha256"]:
        raise ValueError("Line-of-sight artifact differs from its seal")
    return raw


def projection(read, burst, assets, expected_clocks, manifest):
    doc = json.loads(verified(read, assets, JSON_PATH))
    if (
        doc["schema"] != "leo.rooftop-los-metrics/v1"
        or doc["algorithm_name"] != "FULLSAMP05"
        or doc["recording"] != burst
        or doc["source_capture_sha256"] != manifest
        or [c["clock"] for c in doc["clocks"]] != [c["clock"] for c in expected_clocks]
    ):
        raise ValueError("LOS measurements do not belong to the verified clock set")
    fields = ("clock", "name", "norad", "association", "acceleration", "change", "absolute")
    result = {"status": doc["status"], "clocks": [{k: c[k] for k in fields} for c in doc["clocks"]]}
    if "history" in doc:
        result["history_status"] = doc["history"]["status"]
    return result


def export(data):
    """Compose sealed per-scan CSV rows using their published field order."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    fields = list(contract.CSV_FIELDS)
    writer.writerow(fields)
    for burst, manifest, clocks, raw in data:
        try:
            reader = csv.reader(io.StringIO(raw.decode("utf-8"), newline=""), strict=True)
            if next(reader, None) != fields:
                raise ValueError("Unexpected LOS metric CSV columns")
            read_clocks = []
            for row in reader:
                if len(row) != len(fields):
                    raise ValueError("Unexpected LOS metric CSV record")
                values = dict(zip(fields, row, strict=True))
                if (
                    values["recording"] != burst
                    or values["algorithm_name"] != "FULLSAMP05"
                    or values["source_capture_sha256"] != manifest
                    or values["scan_status"] != ("analyzed" if clocks else "no_clock")
                ):
                    raise ValueError("LOS metric CSV row does not match its science capture")
                read_clocks.append(values["clock"])
                writer.writerow(row)
            if read_clocks != ([str(c["clock"]) for c in clocks] or [""]):
                raise ValueError("LOS metric CSV clock rows differ from the verified scan")
        except csv.Error as exc:
            raise ValueError("Invalid LOS metric CSV") from exc
    return output.getvalue().encode("utf-8")
