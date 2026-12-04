"""Supply eighth-sample FFT windows to the archived marker and XYZ bit tests."""

import json

import numpy as np
from fine_sync_fractional import HALF_WIDTH, UPSAMPLE, interpolate
from payload_replay import fields, wide, xyz


class IQWindows:
    def __init__(self, iq):
        self.iq = iq

    def __len__(self):
        return len(self.iq)

    def __getitem__(self, indices):
        # Both existing FFT readers request consecutive samples per OFDM symbol.
        q = np.rint(UPSAMPLE * indices[:, 0]).astype(int)
        if not np.array_equal(indices, q[:, None] / UPSAMPLE + np.arange(indices.shape[1])):
            raise ValueError("expected consecutive samples at eighth-sample precision")
        if q.min() < HALF_WIDTH * UPSAMPLE or (
            q.max() / UPSAMPLE + indices.shape[1] + HALF_WIDTH > len(self.iq)
        ):
            raise ValueError("fractional FFT aperture crosses the capture boundary")
        return interpolate(self.iq, q, indices.shape[1])


class FractionalFields:
    def __init__(self, raw, pairs, source, directory, *, receipt=None):
        self.samples = IQWindows(raw)
        self.arc = wide.source_aperture(source, reference_edges=fields.MEASURED_EDGES)
        if receipt is None:
            receipt = json.loads((directory / "verified.json").read_bytes())
        stats = receipt["per_frame_statistics"][0]
        self.rails = np.flatnonzero(
            ((pairs == stats["adc_minimum"]) | (pairs == stats["adc_maximum"])).any(axis=1)
        )
        if self.arc.shift or len(self.rails) != receipt["clipped_samples"]:
            raise ValueError("native aperture or ADC-rail count differs from verified source")

    def layouts(self, rows):
        out = []
        for row in rows:
            start, cfo = row["sample_index"], row["cfo_hz"]
            values = fields.products(self.samples, start, cfo, self.arc.center_bin)
            out.extend(fields.all_layouts(values, self.arc.covered(fields.DATA, cfo)))
        return out

    def stack_evidence(self, frames, *, num_blocks):
        plan = xyz.soft.window_plan(
            [r["sample_index"] for r in frames],
            len(self.samples),
            fields.SOURCE_RATE,
            num_blocks=num_blocks,
            aperture=(int(fields.T.min()) - HALF_WIDTH, int(fields.T.max()) + HALF_WIDTH),
        )
        original = len(plan)
        # The existing clipping veto has a 64-sample guard, larger than the 48-tap radius.
        plan = xyz.clean_apertures(plan, self.rails)
        # Require the actual interpolator supports to stay in their blocks and disjoint.
        edges = np.linspace(0, len(self.samples), num_blocks + 1, dtype=int)
        apertures = []
        for start, (block, shifts) in plan.items():
            for shift in (0, *shifts):
                lo = start + shift + fields.T.min() - HALF_WIDTH
                hi = start + shift + fields.T.max() + 1 + HALF_WIDTH
                if lo < edges[block] or hi > edges[block + 1]:
                    raise ValueError("fractional support crosses a held-out block")
                apertures.append((lo, hi))
        intervals = sorted(apertures)
        if any(a[1] > b[0] for a, b in zip(intervals, intervals[1:], strict=False)):
            raise ValueError("fractional control apertures overlap")
        used, z = xyz.soft.extract(
            self.samples,
            frames,
            fields.SOURCE_RATE,
            fields.SOURCE_RATE,
            center=self.arc.center_bin,
            plan=plan,
        )
        for rec, arms in zip(used, z, strict=True):
            nominal, neighbor = xyz.visible_fields(self.arc, rec["cfo_hz"])
            arms[:4, ~nominal] = np.nan
            arms[4, ~neighbor] = np.nan
        return used, z.real, original

    def stack(self, frames, family):
        """Reproduce the archived physical-block experiment."""
        used, values, original = self.stack_evidence(frames, num_blocks=xyz.soft.NUM_BLOCKS)
        block_indices = [r["block"] for r in used]
        blocks, means = xyz.soft.block_means(values, block_indices)
        decisions, null = xyz.soft.inference(blocks, means)
        if decisions:
            xyz.campaign_test(decisions, null, family)
        return dict(
            used_epochs=len(used),
            excluded_for_control_windows=len(frames) - original,
            excluded_clipped=original - len(used),
            block_counts=np.bincount(block_indices, minlength=xyz.soft.NUM_BLOCKS).tolist(),
            tested_by_axis={a: sum(d["axis"] == a for d in decisions) for a in "XYZ"},
            passed=[d for d in decisions if d["passes"]],
            high_prefix_bits=xyz.soft.prefix_lengths(decisions),
            decisions=decisions,
        )
