"""Build the offline land/lake atlas from byte-pinned, public-domain Natural Earth GeoJSON.

Inputs land.json and lakes.json come from github.com/nvkelso/natural-earth-vector
tag v5.1.2, geojson/ne_10m_{land,lakes}.geojson. Runtime plotting reads the
result without network access. Native shoreline vertices are rounded to 0.00001°.
"""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

SOURCES = {
    "land": "1ac90796408bc6ad6911d69448485d3c4dbf2190370080368a09976e1c9f7416",
    "lakes": "2d036f53dedec578001c5c30c2959ee7d4eebc1306900fa4367c49929ec8f2d9",
}


def build(folder, output):
    world = Image.new("L", (1440, 720))
    draw = ImageDraw.Draw(world)
    deltas, starts, boxes, colors = [], [0], [], []
    for layer, (name, expected) in enumerate(SOURCES.items(), start=1):
        data = (folder / f"{name}.json").read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"Unexpected Natural Earth source digest for {name}")
        for feature in json.loads(data)["features"]:
            # Natural Earth includes a synthetic QA sentinel at 0°N, 0°E.
            if feature["properties"]["featurecla"] == "Null island":
                continue
            geometry = feature["geometry"]
            polys = geometry["coordinates"]
            if geometry["type"] == "Polygon":
                polys = [polys]
            for polygon in polys:
                for depth, ring in enumerate(polygon):
                    xy = np.asarray(ring)[:, :2]
                    color = layer if depth == 0 else layer - 1
                    ll = np.rint(xy * 100_000).astype(np.int32)
                    deltas.append(np.diff(ll, prepend=[[0, 0]], axis=0).astype(np.int32))
                    starts.append(starts[-1] + len(ll))
                    boxes.append([*xy.min(axis=0), *xy.max(axis=0)])
                    colors.append(color)
                    pixels = np.column_stack(((xy[:, 0] + 180) * 4, (90 - xy[:, 1]) * 4))
                    draw.polygon([tuple(p) for p in pixels], fill=color)
    np.savez_compressed(
        output,
        deltas=np.vstack(deltas),
        starts=np.array(starts, np.int32),
        bounds=np.asarray(boxes),
        colors=np.array(colors, np.uint8),
        world=np.asarray(world),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.folder, args.output)
