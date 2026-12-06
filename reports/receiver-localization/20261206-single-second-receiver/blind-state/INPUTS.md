# Native receiver inputs for the paired motion-fit experiment

The scan roster is the frozen `../20261205-ten-hour-rooftop-review/scans.csv`. Each scan's archived report seal must have the digest in that roster. For scans with a frame clock, the extractor verifies the archived science receipt, its manifest identity and the SHA-256 of each of its forty 25 ms science refills. The endpoint witness is separate. Reading those refills gives one second of complex CI16 per recording at 60 MS/s.

The extractor uses the installed FULLSAMP05 release `fullsamp05-b229a7d390a1`. For every eligible frame it repeats the native carrier read at the nominal D24 record address. The preamble-derived frame start, local CFO, guarded aperture and two displaced control offsets come from the archived analysis and its original window-selection algorithm. The extractor compares its double-precision result against every D24 raw soft-value cube retained by the station, before casting to float32 for storage. All finite elements must match to absolute and relative tolerance 1e-12, and the missing values must agree. Each scan has a JSON receipt with comparison counts, maximum absolute difference, frame counts, fold sizes, and finite-element counts. Scans without an acquired clock have empty receipts.

Each `inputs/<recording>-cNN.npz` represents one production clock. The `soft` array is indexed as follows.

| Dimension | Order |
| --- | --- |
| Frame | Native slots having a clean aperture and eligible for the archived full-window analysis. The `slot` array identifies each original slot. |
| Phase reader | Joint 129-carrier estimate, 17-carrier SSS estimate. These readers share the same IQ. |
| Placement | Target, following symbol, displaced by nominally 342 µs, displaced by nominally 620 µs. The last two actual offsets in samples are in `control_shifts`. |
| Coordinate | X, Y, Z |
| Bit | 0 (LSB) through 63 (MSB) |

A positive soft value favors bit zero. A negative value favors bit one. A NaN denotes an unavailable carrier. Values are phase projections; the native readout uses bounded projections on all joint-129 fields and on SSS-17 Z. For example, `soft[:, :, 0, 2, 63]` selects the two readers' target-position measurements of Z63 for every frame. Neither phase reader, control, or bit is filtered by the sign of the production trajectory or by whether that bit passed production's acceptance checks.

`counter8` is the hardware frame start in eighths of a 60 MS/s sample. `time_s` is measured from the first science sample of the recording. `fold` exactly matches the production `FS04-four-directions-20261204-v1` four-way random assignment of physical receiver milliseconds. Frames in the same receiver millisecond of a recording share a fold across clocks. These folds assess prediction within the recorded second. `cfo_hz` is the stored native preamble correction argument used by the carrier readout. The extractor uses no orbital elements, station position, fitted coordinate values, or propagated labels.

Rerun `extract_inputs.py` with the station analysis Python at `/opt/leo-xyz/runtime/venv/bin/python`. The `--shard I --shards N` arguments partition the roster by index. The unsharded run checks that the entire roster is represented before writing `input-complete.json`. A scan receipt is published atomically after its clock files. The experiment can therefore resume after interruption. The nominal address makes this a controlled test of the motion fit conditional on the production frame acquisition and field layout.
