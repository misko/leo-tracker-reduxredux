"""Seal joint trajectory choices and held XYZ evidence for one recording."""

import numpy as np
from matplotlib.figure import Figure

from . import fullsamp07_production as solver
from .recovery_report import write


def publish(output, recording, manifest_sha256, clocks):
    counts = dict.fromkeys(solver.SOURCES, 0)
    native = qualified_signs = 0
    if len({c["clock"] for c in clocks}) != len(clocks):
        raise ValueError("Duplicate FULLSAMP07 clock")
    figure = Figure(figsize=(12, 1.8 + 2.1 * max(1, len(clocks))), layout="constrained")
    figure.suptitle(
        f"FULLSAMP07 · {recording}\nTrajectory selection and random held-frame RF agreement"
    )
    if not clocks:
        empty = figure.subplots()
        empty.set_axis_off()
        empty.text(0.5, 0.5, "No acquired frame clock", transform=empty.transAxes, ha="center")
    else:
        layout = figure.add_gridspec(len(clocks), 2, width_ratios=(1, 2.1))
    for index, clock in enumerate(clocks):
        if clock["recording"] != recording or clock["schema"] != solver.SCHEMA:
            raise ValueError("FULLSAMP07 trajectory provenance differs from the recording")
        sources = clock["source_frames"]
        if (
            set(sources) != set(counts)
            or any(type(n) is not int or n < 0 for n in sources.values())
            or sum(sources.values()) != clock["native_frames"]
            or clock["native_frames"] - sources["unavailable"] != clock["predicted_frames"]
        ):
            raise ValueError("Inconsistent FULLSAMP07 trajectory coverage")
        for key in counts:
            counts[key] += sources[key]
        native += clock["native_frames"]
        qualified, matched = (
            np.asarray(clock[key]) for key in ("qualified_counts", "matched_counts")
        )
        if (
            qualified.shape != (4, 3, 64)
            or matched.shape != qualified.shape
            or qualified.dtype.kind not in "iu"
            or matched.dtype.kind not in "iu"
            or np.any(matched < 0)
            or np.any(matched > qualified)
            or np.any(qualified > clock["predicted_frames"])
        ):
            raise ValueError("Invalid FULLSAMP07 held sign counts")
        qualified_signs += int(qualified[0].sum())
        coverage = figure.add_subplot(layout[index, 0])
        labels = [name for name in counts if sources[name]]
        coverage.barh(labels, [sources[name] for name in labels], color="#197b78")
        fraction = f"{clock['predicted_frames']}/{clock['native_frames']}"
        coverage.set(
            title=f"Clock {clock['clock']} · {fraction} predicted",
            xlabel="Native frame observations",
        )
        rates = np.divide(
            100.0 * matched, qualified, out=np.full(qualified.shape, np.nan), where=qualified > 0
        )
        # Choose the strongest misplaced control separately for every axis and bit.
        controls = np.fmax.reduce(rates[1:])
        heatmap = figure.add_subplot(layout[index, 1])
        image = heatmap.imshow(
            np.vstack((rates[0], controls))[:, ::-1],
            aspect="auto",
            interpolation="nearest",
            vmin=0,
            vmax=100,
            cmap="viridis",
        )
        heatmap.set_xticks([0, 15, 31, 47, 63], ["MSB 63", "48", "32", "16", "LSB 0"])
        heatmap.set_yticks(
            range(6), ["X target", "Y target", "Z target", "X control", "Y control", "Z control"]
        )
        heatmap.set_title("Qualified signs on held frames · strongest displaced control")
        figure.colorbar(image, ax=heatmap, label="Agreement (%)")
    figure.savefig(output / "fullsamp07-selection.png", dpi=135)
    figure.clear()
    summary = dict(
        algorithm_name=solver.ALGORITHM,
        profile=solver.METHOD,
        native_frames=native,
        predicted_frames=native - counts["unavailable"],
        source_frames=counts,
        qualified_target_signs=qualified_signs,
        artifact="full/fullsamp07.json",
        figure="full/fullsamp07-selection.png",
    )
    write(
        output / "fullsamp07.json",
        dict(
            schema="leo.rooftop-fullsamp07/v1",
            recording=recording,
            source_manifest_sha256=manifest_sha256,
            **summary,
            clocks=clocks,
        ),
    )
    return summary
