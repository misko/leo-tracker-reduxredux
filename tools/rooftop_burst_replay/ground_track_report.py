"""Publish independently labelled geographic diagnostics for each FULLSAMP05 clock."""

import json

from leo.contracts.rooftop_ground_tracks import MAPPED, filenames

from . import ground_track, ground_track_maps


def write_json(path, document):
    path.write_text(json.dumps(document, allow_nan=False, separators=(",", ":")) + "\n")


def publish(output, recording, primary, orbit_rows, *, catalog_reader, motion_reader):
    if primary["algorithm_name"] != "FULLSAMP05" or primary["source"]["duration_s"] != 1:
        raise ValueError("Ground tracks require a FULLSAMP05 one-second science interval")
    ledgers = {}
    for clock in primary["clocks"]:
        number = clock["clock"]
        selection = orbit_rows.get(number, {})
        if selection.get("reason_code") == "orbital_input_unavailable":
            raise ValueError(selection["reason"])
        if selection.get("status") not in MAPPED:
            continue
        name = clock.get("motion_artifact")
        if name is not None:
            if name != f"clock-{number:02d}-fullsamp04-motion.json":
                raise ValueError("Unexpected motion ledger for mapped clock")
            ledgers[number] = motion_reader(name)
    tracks = ground_track.build(
        recording, primary, orbit_rows, catalog_reader=catalog_reader, motion_ledgers=ledgers
    )
    rows = []
    for clock in primary["clocks"]:
        number = clock["clock"]
        item = tracks[number]
        if item["clock"] != number:
            raise ValueError("Map clock differs from the measured clock")
        accepted = orbit_rows.get(number, {}).get("status")
        if accepted in MAPPED and item["status"] != accepted:
            raise ValueError(f"Unable to reproduce accepted orbital match: {item.get('reason')}")
        agreement = item.get("tle_agreement", {})
        if agreement.get("reason_code") == "table_unavailable":
            raise ValueError(agreement["reason"])
        filename = filenames(number)["json"]
        row = dict(clock=number, status=item["status"], json=filename)
        if item.get("reason"):
            row["reason"] = item["reason"]
        if item["status"] in MAPPED:
            images = ground_track_maps.render(output, recording.name, item)
            row.update(global_png=images["global"], local_png=images["local"])
        write_json(output / filename, item)
        rows.append(row)
    manifest = dict(
        schema="leo.rooftop-ground-tracks/v1",
        recording=recording.name,
        algorithm_name="FULLSAMP05",
        status="analyzed" if rows else "no_clock",
        clocks=rows,
    )
    write_json(output / "ground-tracks.json", manifest)
    return manifest
