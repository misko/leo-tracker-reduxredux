"""Publish an offline ADAPTID03 Doppler plot beside its original rooftop scan."""

import argparse
import hashlib
import io
import json
from pathlib import Path

from PIL import Image

from leo.storage.fast_scan import immutable_bytes, immutable_json


def publish(directory: Path, plot_path: Path, receipt_path: Path) -> None:
    receipt = json.loads(receipt_path.read_bytes())
    report = json.loads((directory / "report.json").read_bytes())
    content = plot_path.read_bytes()
    image_hash = hashlib.sha256(content).hexdigest()
    source = hashlib.sha256((directory / "run.json").read_bytes()).hexdigest()
    if (
        receipt["run_id"] != directory.name
        or report["run_id"] != directory.name
        or receipt["source_manifest_sha256"] != source
        or report["source_manifest_sha256"] != source
        or receipt["png_sha256"] != image_hash
    ):
        raise ValueError("ADAPTID03 receipt differs from the capture or plot")
    with Image.open(io.BytesIO(content), formats=("PNG",)) as image:
        image.verify()
    immutable_bytes(directory / "adaptid03-doppler.png", content)
    immutable_json(directory / "adaptid03-doppler.json", {
        "schema": "leo.adaptid03-doppler/v1",
        "run_id": directory.name,
        "source_manifest_sha256": source,
        "png_sha256": image_hash,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("plot", type=Path)
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    publish(args.directory, args.plot, args.receipt)
