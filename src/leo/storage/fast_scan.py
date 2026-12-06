"""Verified fast-scan source snapshots and immutable UI publications."""

import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path

from leo.contracts.digests import canonical_digest, canonical_json_bytes
from leo.storage.uri import confined_path
from leo.storage.writer import _fsync_directory


def safe_id(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value):
        raise ValueError("invalid fast-scan identifier")
    return value


def immutable_json(path, document):
    immutable_bytes(path, canonical_json_bytes(document))


def immutable_bytes(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{uuid.uuid4().hex}.partial")
    with temporary.open("xb") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    try:
        try:
            os.link(temporary, path)
            _fsync_directory(path.parent)
        except FileExistsError:
            if path.read_bytes() != content:
                raise ValueError("immutable fast-scan publication changed") from None
    finally:
        temporary.unlink()


class FastSegmentSource:
    def __init__(self, entry, *, start_sequence=0, stop_sequence=None):
        from leo.storage.short_window import ShortWindowReader

        self.reader = ShortWindowReader(Path(entry["path"]))
        if self.reader.manifest_sha256 != entry["manifest_digest"]:
            raise ValueError("fast-scan source manifest changed")
        self.manifest_digest = self.reader.manifest_sha256
        self.receiver_ids = self.reader.manifest.receiver_ids
        self.radio = self.reader.manifest.radio
        self.targets = {t["target_id"]: t for t in self.reader.manifest.configuration["targets"]}
        configuration = self.reader.manifest.configuration
        if (
            configuration.get("sample_rate_hz") != self.reader.manifest.sample_rate_hz
            or self.reader.manifest.sample_rate_hz not in (2500000, 10000000)
            or (
                self.reader.manifest.sample_rate_hz == 10000000
                and self.reader.manifest.schema_version != 2
            )
        ):
            raise ValueError("fast-scan source requires v1 2.5 MS/s or native v2 10 MS/s")
        if not self.targets or len(self.targets) != len(configuration["targets"]):
            raise ValueError("fast-scan targets must be nonempty and unique")
        for target in self.targets.values():
            if (
                target.get("edge") not in ("lower", "upper")
                or target.get("channel") not in range(1, 9)
                or type(target.get("rf_center_hz")) is not int
                or type(target.get("lnb_lo_hz")) is not int
            ):
                raise ValueError("fast-scan GLRT requires an explicit channel and RF/LO hypothesis")
        if not 1 <= self.reader.manifest.window_count <= 4096:
            raise ValueError("fast-scan segment must contain 1 to 4096 windows")
        self.start_sequence = start_sequence
        self.stop_sequence = (
            self.reader.manifest.window_count if stop_sequence is None else stop_sequence
        )
        if (
            type(self.start_sequence) is not int
            or type(self.stop_sequence) is not int
            or not 0
            <= self.start_sequence
            < self.stop_sequence
            <= self.reader.manifest.window_count
        ):
            raise ValueError("fast-scan window scope lies outside the sealed segment")

    def windows(self):
        from leo.scanner.fast_scan_analysis import VerifiedFastWindow

        for w in self.reader.windows(
            start_sequence=self.start_sequence, stop_sequence=self.stop_sequence
        ):
            yield VerifiedFastWindow(
                w.index.sequence,
                w.index.iq_sha256,
                w.index.acquisition,
                self.targets[w.index.target_id],
                w.samples,
                sample_rate_hz=self.reader.manifest.sample_rate_hz,
            )


class FastScanStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        if self.root == Path("/mnt/qnap01") or Path("/mnt/qnap01") in self.root.parents:
            raise ValueError("fast-scan output must be local")

    def _path(self, namespace, name=None):
        # Resolve each owned descendant through the storage confinement port.
        # Missing roots are permitted for read-only empty UI listings.
        if not self.root.exists():
            return self.root / namespace if name is None else self.root / namespace / name
        candidate = self.root / namespace if name is None else self.root / namespace / name
        return confined_path(self.root, candidate, must_exist=False)

    def inventory(self, recording, *, verify_windows=True):
        """Bind the sealed segment headers. A streaming consumer can verify each payload itself."""
        from leo.storage.short_window import ShortWindowReader

        recording = Path(recording).resolve(strict=True)
        paths = (
            [recording]
            if (recording / "manifest.json").is_file()
            else sorted(
                p.parent
                for p in recording.glob("*/manifest.json")
                if not p.parent.name.startswith(".")
            )
        )
        if not paths:
            raise ValueError("no sealed fast-scan segments")
        entries = []
        previous = None
        generation = None
        configuration_digest = None
        previous_end = None
        for path in paths:
            reader = ShortWindowReader(path)
            binding = canonical_digest(
                [reader.manifest.configuration, reader.manifest.radio, reader.manifest.receiver_ids]
            )
            if configuration_digest is not None and binding != configuration_digest:
                raise ValueError("mixed fast-scan configurations or radios")
            configuration_digest = binding
            entry = {
                "scope": f"segment-{len(entries):08d}",
                "path": str(path),
                "manifest_digest": reader.manifest_sha256,
                "windows": reader.manifest.window_count,
            }
            segment = FastSegmentSource(entry)
            for w in segment.windows() if verify_windows else ():
                visit = w.acquisition["global_visit"]
                current_generation = w.acquisition.get("generation")
                if previous is not None and visit != previous + 1:
                    raise ValueError("nonconsecutive visit inventory")
                if previous is not None and current_generation != generation:
                    raise ValueError("mixed stream generations")
                start = w.acquisition.get("sample_start")
                if type(start) is int and previous_end is not None and start < previous_end:
                    raise ValueError("overlapping or regressed sample counters")
                end = w.acquisition.get("sample_end")
                if type(end) is int:
                    previous_end = end
                previous = visit
                generation = current_generation
            entries.append(entry)
        inventory = {
            "schema_version": 1,
            "kind": "fast-scan-source",
            "recording_name": recording.name,
            "segments": entries,
            "window_count": sum(e["windows"] for e in entries),
        }
        digest = canonical_digest(inventory)
        session_id = "fast-" + digest.removeprefix("sha256:")[:32]
        return session_id, digest, inventory

    def publish_inventory(self, session_id, inventory):
        if session_id != "fast-" + canonical_digest(inventory)[7:39]:
            raise ValueError("Source inventory identity mismatch")
        immutable_json(self._path("fast-scan-inputs", f"{safe_id(session_id)}.json"), inventory)

    def ingest(self, recording):
        session, digest, inventory = self.inventory(recording)
        self.publish_inventory(session, inventory)
        return session, digest, inventory

    def source(self, session_id, digest):
        path = self._path("fast-scan-inputs", f"{safe_id(session_id)}.json")
        doc = json.loads(path.read_bytes())
        if canonical_digest(doc) != digest:
            raise ValueError("fast-scan inventory changed")
        return doc

    def publish(self, run_id, report):
        immutable_json(self._path("fast-scan-reports", f"{safe_id(run_id)}.json"), report)

    def publish_tracking_input(self, run_id, document):
        path = self._path("fast-scan-tracking-inputs", f"{safe_id(run_id)}.json")
        immutable_json(path, document)
        return path

    def export_replay_inputs(self, run_id, destination):
        """Copy public GLRT evidence into a new isolated local store, without IQ.

        Preserve the tracking bytes and their job identity. The immutable source
        inventory still refers to the original read-only segments; this export
        does not claim to re-verify or duplicate the raw recording.
        """
        destination = Path(destination).resolve()
        if (destination == self.root or self.root.is_relative_to(destination)
                or destination.is_relative_to('/mnt/qnap01')):
            raise ValueError('A new local replay store distinct from its source is required')
        tracking_path = self.tracking_input_path(run_id)
        tracking_bytes = tracking_path.read_bytes()
        tracking = json.loads(tracking_bytes)
        source = tracking['source']
        inventory = self.source(source['session_id'], source['input_manifest_sha256'])
        report_path = self._path('fast-scan-reports', f'{safe_id(run_id)}.json')
        report_bytes = report_path.read_bytes()
        report = json.loads(report_bytes)
        if report['run_id'] != run_id or report['session_id'] != source['session_id']:
            raise ValueError('Native report and tracking input disagree')
        inventory_path = self._path('fast-scan-inputs', f"{safe_id(source['session_id'])}.json")
        inventory_bytes = inventory_path.read_bytes()
        if json.loads(inventory_bytes) != inventory:
            raise ValueError('Source inventory changed during export')
        payloads = [(tracking_path, tracking_bytes), (report_path, report_bytes),
                    (inventory_path, inventory_bytes)]
        if any(path.read_bytes() != data for path, data in payloads):
            raise ValueError('Native evidence changed during export')
        destination.mkdir(parents=True, exist_ok=False)
        target = FastScanStore(destination)
        files = []
        for original, data in payloads:
            relative = original.relative_to(self.root)
            path = confined_path(target.root, target.root / relative, must_exist=False)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('xb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            files.append(dict(path=str(relative), sha256=hashlib.sha256(data).hexdigest()))
        receipt = dict(schema_version=1, kind='algo07-star-native-evidence', run_id=run_id,
                       source_root=str(self.root), session_id=source['session_id'], files=files,
                       input_sha256='sha256:'+hashlib.sha256(tracking_bytes).hexdigest(),
                       raw_iq_reverified=False, numerical_inference_run=False)
        immutable_json(destination / 'algo07-star-input.json', receipt)
        return receipt

    def publish_orbits(self, run_id, artifacts, provenance):
        from leo.contracts.digests import sha256_digest
        from leo.contracts.fast_scan_orbits import PLOT_NAMES

        if set(artifacts) != set(PLOT_NAMES):
            raise ValueError("four standard orbit PNGs required")
        folder = self._path("fast-scan-orbits-v1", safe_id(run_id))
        folder.mkdir(parents=True, exist_ok=True)
        entries = []
        for name in PLOT_NAMES:
            data = artifacts[name]
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("invalid orbit PNG")
            digest = sha256_digest(data)
            path = self._path("fast-scan-orbits-v1", f"{safe_id(run_id)}/{digest[7:]}.png")
            if path.exists():
                if path.read_bytes() != data:
                    raise ValueError("orbit artifact digest collision")
            else:
                temporary = path.with_name(f".{uuid.uuid4().hex}.partial")
                with temporary.open("xb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
            entries.append({"name": name, "sha256": digest, "byte_count": len(data)})
        manifest_path = self._path("fast-scan-orbits-v1", f"{safe_id(run_id)}/manifest.json")
        immutable_json(
            manifest_path,
            {
                "schema_version": 1,
                "run_id": run_id,
                "artifacts": entries,
                "provenance": provenance,
            },
        )

    def orbit_manifest(self, run_id):
        path = self._path("fast-scan-orbits-v1", f"{safe_id(run_id)}/manifest.json")
        return json.loads(path.read_bytes()) if path.exists() else {"artifacts": []}

    def orbit_artifact(self, run_id, name):
        from leo.contracts.digests import sha256_digest

        entries = self.orbit_manifest(run_id)["artifacts"]
        entry = next((a for a in entries if a["name"] == name), None)
        if entry is None:
            raise FileNotFoundError(name)
        digest = entry["sha256"]
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ValueError("invalid artifact digest")
        path = self._path("fast-scan-orbits-v1", f"{safe_id(run_id)}/{digest[7:]}.png")
        data = path.read_bytes()
        if sha256_digest(data) != digest or len(data) != entry["byte_count"]:
            raise ValueError("orbit PNG integrity check failed")
        return data

    def automatic_status(self, recording_id):
        path = self._path("fast-scan-automatic", f"{safe_id(recording_id)}.json")
        return json.loads(path.read_bytes()) if path.exists() else None

    def update_automatic(self, recording_id, **changes):
        document = self.automatic_status(recording_id) or {"recording_id": recording_id}
        document.update(changes, updated_utc_ns=time.time_ns())
        path = self._path("fast-scan-automatic", f"{safe_id(recording_id)}.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.partial")
        with temporary.open("xb") as stream:
            stream.write(canonical_json_bytes(document))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        _fsync_directory(path.parent)
        return document

    def automatic_page(self, limit=100, *, scan_kind=None):
        if not 1 <= limit <= 100:
            raise ValueError("invalid page limit")
        paths = sorted(
            self._path("fast-scan-automatic").glob("*.json"),
            key=lambda p: p.stat().st_mtime_ns,
            reverse=True,
        )
        if scan_kind is None:
            return {"items": [self.automatic_status(p.stem) for p in paths[:limit]]}
        items = []
        for path in paths:
            status = self.automatic_status(path.stem)
            if status is not None and status.get("scan_kind", "standard") == scan_kind:
                items.append(status)
                if len(items) == limit:
                    break
        return {"items": items}

    def automatic_workspace(self, recording_id):
        path = self._path("fast-scan-automatic-work", safe_id(recording_id))
        path.mkdir(parents=True, exist_ok=True)
        return path

    def tracking_input_path(self, run_id):
        return self._path("fast-scan-tracking-inputs", f"{safe_id(run_id)}.json")

    def exported_tracking_inputs(self):
        """Public local input port, newest first; independent of automatic status."""
        paths = sorted(self._path("fast-scan-tracking-inputs").glob("*.json"),
                       key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
        return [self.tracking_input_path(path.stem) for path in paths]

    def page(self, limit=20):
        if not 1 <= limit <= 100:
            raise ValueError("invalid page limit")
        root = self._path("fast-scan-reports")
        paths = sorted(root.glob("*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True)[
            :limit
        ]
        return {"items": [self.detail(p.stem, include_points=False) for p in paths]}

    def detail(self, run_id, include_points=True):
        path = self._path("fast-scan-reports", f"{safe_id(run_id)}.json")
        if not path.is_file():
            raise FileNotFoundError(run_id)
        report = json.loads(path.read_bytes())
        if not include_points:
            report.pop("points", None)
        return report


class FastScanReaderProvider:
    def __init__(self, store):
        self.store = store

    def open(self, execution, scope_key):
        inventory = self.store.source(execution.session_id, execution.input_manifest_digest)
        matches = [e for e in inventory["segments"] if e["scope"] == scope_key]
        if len(matches) != 1:
            raise ValueError("unknown fast-scan segment scope")
        return FastSegmentSource(matches[0])

    def open_scope(self, *args):
        raise ValueError("fast scans use segment scopes")

    def close(self):
        pass
