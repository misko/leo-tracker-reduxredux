import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { adaptiveDetailFixture, adaptivePageFixture } from "./adaptive-fixtures";
import type {
  RecordingDetailV1,
  RecordingSearchResponseV1,
  SystemStatusV1,
} from "./contracts.generated";

const analysis = {
  state: "complete" as const,
  current_run: {
    run_id: "run-test",
    pipeline_release: "analysis-test",
    state: "complete" as const,
    started_at: "2026-08-19T00:00:00Z",
    finished_at: "2026-08-19T00:00:01Z",
    is_current: true as const,
  },
  coverage: {
    analyzed_fraction: 1,
    analyzed_seconds: 0.01,
    dwell_seconds: 0.01,
    description: "complete",
  },
  failure_reason: null,
  no_result_reason: null,
  product_count: 0,
};

const summary: RecordingSearchResponseV1 = {
  schema_version: 1,
  total: 1,
  next_cursor: null,
  items: [{
    schema_version: 1,
    session_id: "test-session",
    title: "TEST pilot window",
    started_at: "2026-08-19T00:00:00Z",
    duration_seconds: 0.01,
    source_type: "TEST",
    tags: ["TEST"],
    hold: { held: true, reason: "TEST fixture" },
    capture_health: "complete",
    storage_state: "available",
    profile_name: "Test profile",
    radio_count: 1,
    analysis,
  }],
};

const activeQueue = {
  schema_version: 1 as const,
  generated_at: "2026-08-20T03:00:00Z",
  returned_count: 2,
  truncated: false,
  items: [
    {
      schema_version: 1 as const, job_id: 101, run_id: "run-live", session_id: "capture-live",
      pipeline_release_id: "a".repeat(40), stage_key: "path-pilot-scan",
      description: "Search GLRT64, Symbolwise, and Anchor-8 pilot responses", state: "leased" as const,
      resource_class: "heavy" as const, scope_kind: "receiver_path" as const,
      stream_id: "stream-0", radio_id: "radio-a", receiver_id: 1, worker_id: "worker-2",
      created_at: "2026-08-20T02:59:00Z", updated_at: "2026-08-20T03:00:00Z",
    },
    {
      schema_version: 1 as const, job_id: 102, run_id: "run-live", session_id: "capture-live",
      pipeline_release_id: "a".repeat(40), stage_key: "paired-scientific-report",
      description: "Align both radios on the shared time domain", state: "pending" as const,
      resource_class: "cpu" as const, scope_kind: "paired" as const,
      stream_id: null, radio_id: null, receiver_id: null, worker_id: null,
      created_at: "2026-08-20T02:59:00Z", updated_at: "2026-08-20T02:59:00Z",
    },
  ],
};

const acquisitionQueue = {
  schema_version: 1 as const,
  generated_at: "2026-08-20T03:00:00Z",
  returned_count: 2,
  truncated: false,
  items: [
    {
      schema_version: 1 as const, operation_id: 201,
      operation_key: "scheduled-dwell:live-60s:2026-08-20T03:00:00+00:00",
      kind: "scheduled_recording" as const, state: "leased" as const,
      profile_name: "live-60s", radio_ids: ["radio-a", "radio-b"],
      worker_id: "capture-supervisor:station:123", scheduled_for: "2026-08-20T03:00:00Z",
      attempt_count: 1, error: null,
    },
    {
      schema_version: 1 as const, operation_id: 202,
      operation_key: "scan-after:scheduled-dwell:live-60s:2026-08-20T03:00:00+00:00",
      kind: "scanner_sweep" as const, state: "pending" as const,
      profile_name: null, radio_ids: [], worker_id: null,
      scheduled_for: "2026-08-20T03:01:00Z", attempt_count: 0, error: null,
    },
  ],
};

const scannerReport = {
  schema_version: 1 as const,
  kind: "starlink_scanner_report" as const,
  scan_id: "scan-2d0e49b94b3e4cdf",
  radio_id: "radio_pluto_5d4d",
  radio_serial: "serial-5d4d",
  capture_elapsed_ms: 1557.04,
  analysis_elapsed_ms: 16799.62,
  candidate_only: true as const,
  payload_decoded: false as const,
  configuration: { dwell_ms: 80, gain_mode: "manual", gain_db: 40, glrt64_margin_gate: 0.025 },
  results: Array.from({ length: 8 }, (_, index) => ({
    target: {
      channel: Math.floor(index / 2) + 1,
      edge: index % 2 === 0 ? "lower" as const : "upper" as const,
      rf_center_hz: 10_709_687_500 + index * 230_625_000,
      if_center_hz: 959_687_500 + index * 230_625_000,
    },
    decision: index < 6 ? "active" as const : "no_detection" as const,
    requested_if_center_hz: 959_687_500 + index * 230_625_000,
    actual_if_center_hz: 959_687_500 + index * 230_625_000,
    best_margin: index < 6 ? 0.25 : null,
    first_detection: index < 6 ? { receiver_id: index % 2, probe_start_ms: 20, tracking_cfo_hz: 125_000, margin: 0.25 } : null,
    reason: index < 6 ? "GLRT64 candidate evidence" : "no GLRT64 hit",
  })),
};

const persistentHopCapture = {
    schema_version: 1 as const,
    captured_at: "2026-09-03T02:20:00Z",
    finalized_at: "2026-09-03T02:25:01Z",
    session_id: "scan-hop-2d0e49b94b3e4cdf",
    radio_id: "radio_pluto_5d4d",
    nominal_duration_seconds: 300 as const,
    valid_visit_ms: 120 as const,
    sample_rate_hz: 2500000 as const,
    bandwidth_hz: 2500000 as const,
    visit_count: 2288,
    target_coverage: Array.from({ length: 8 }, (_, index) => ({
      schema_version: 1 as const,
      target_index: index,
      target: {
        channel: index % 4 + 1,
        edge: index < 4 ? "lower" as const : "upper" as const,
        rf_center_hz: 10_709_687_500 + index * 230_625_000,
        if_center_hz: 959_687_500 + index * 230_625_000,
      },
      visit_count: 286,
      valid_sample_count: 85_800_000,
    })),
    capture_outcome: "complete" as const,
    terminal_state: "completed" as const,
    terminal_reason: "complete",
    valid_duty_ppm: 909090,
    continuity_attested: true,
    restoration_status: "restored" as const,
    qualified: true,
    analysis_state: "pending_backpressure" as const,
    analysis_reason: "Full GLRT/CFO analysis awaits a bounded backpressure-aware worker.",
};

const persistentHopStatus = {
  schema_version: 2 as const,
  session_id: persistentHopCapture.session_id,
  analysis_id: "persistent-hop-fractional-glrt64-cfo-v2" as const,
  state: "pending" as const,
  total_visits: persistentHopCapture.visit_count,
  analyzed_visits: 0,
  updated_at: "2026-09-03T02:25:01Z",
  failure_summary: null,
};

const persistentHopHistory = {
  schema_version: 3 as const,
  cursor: 0,
  limit: 5,
  total: 1,
  next_cursor: null,
  items: [{
    schema_version: 3 as const,
    capture: persistentHopCapture,
    analysis: persistentHopStatus,
    available_artifacts: [],
  }],
};

const persistentHopDetail = {
  schema_version: 2 as const,
  capture: persistentHopCapture,
  analysis: persistentHopStatus,
  product: null,
};

const detail: RecordingDetailV1 = {
  ...summary.items[0],
  profile: {
    profile_id: "profile-test",
    name: "Test profile",
    revision: 1,
    sample_rate_hz: 2_500_000,
    bandwidth_hz: 2_500_000,
    dwell_seconds: 0.01,
    center_frequency_hz: 1_709_687_500,
    receiver_count_per_radio: 2,
  },
  radios: [{
    radio_id: "radio-test",
    serial: "serial-test",
    receiver_labels: ["rx0", "rx1"],
    state: "complete",
    captured_samples: 25_000,
    sample_rate_hz: 2_500_000,
    gain_db: [44, 44],
    raw_path: "/srv/bulk/test.ci16",
    sample_loss_observable: false,
    continuity_gaps: 0,
    continuity_missing_samples: 0,
    continuity_missing_seconds: 0,
    continuity_overflows: 0,
    clipped_samples: 0,
    metadata_abi_version: null,
    kernel_buffers: null,
    queue_capacity_refills: null,
    queue_high_water_refills: null,
    enqueue_failures: 0,
    terminal_rejected_gaps: 0,
    terminal_rejected_missing_samples: 0,
    terminal_rejected_overflows: 0,
  }],
  synchronization: {
    mode: "none",
    grade: "not_requested",
    start_skew_ms: null,
    skew_uncertainty_ms: null,
    overlap_seconds: null,
    overlap_fraction: null,
    timing_basis: "imported",
    phase_coherent: false,
  },
  paths: {
    recording_root: "/srv/bulk/test",
    manifest_path: "/srv/bulk/test/manifest.json",
    analysis_root: "/srv/bulk/test/analysis",
  },
  quality: { state: "complete", clipped_fraction: 0, constant_iq_refills: 0, continuity_gaps: 0, note: "Healthy" },
  power: [],
  detection: { state: "candidate", known_pilot_candidate: true, calibrated_detection: false, qin_score: .4, control_score: .02, reason: "Candidate only" },
  whole_dwell: {
    analysis_run_id: "run-test",
    compute_tier: "standard",
    confidence: "candidate",
    confidence_reason: "Uncalibrated candidate evidence",
    candidate_count: 1,
    returned_candidate_count: 1,
    candidate_lineage_truncated: false,
    candidate_coverage: {
      scheduled_windows: 10, complete_windows: 8, searched_receiver_windows: 16,
      searched_samples: 20_000, searched_time_fraction: .8,
      residual_cfo_min_hz: -400_000, residual_cfo_max_hz: 400_000,
      survey_config_digest: "b".repeat(64),
    },
    candidates: [{
      candidate_id: "candidate-1", receiver_key: "0", time_s: .002,
      absolute_epoch_sample: 5000, search_residual_cfo_hz: 225_000,
      baseband_cfo_hz: 225_000, receiver_tuned_center_hz: 1_709_687_500,
      tuned_signal_frequency_hz: 1_709_912_500, verify_score: .4, control_score: .02,
      margin: .38, rank_within_search: 0, track_id: "track-1",
      calibration_digest: "c".repeat(64), parent_survey_config_digest: "b".repeat(64),
    }],
    controls: {
      state: "complete", thresholds_calibrated: false, specificity_claimed: false,
      passed_candidate_count: 1, best_held_out_margin: .38, best_surrogate_margin: .35,
      rejection_reasons: ["specificity uncalibrated"], reason: "Research gate passed",
    },
  },
  qam: {
    state: "complete", combined_accuracy: .88, receiver_accuracy: [.75, .8],
    rms_evm: .63, frame_count: 6, known_symbols_only: true,
    receiver_metrics: [{
      receiver_key: "0", candidate_epoch_sample: 2063, baseband_cfo_hz: 364_150.85,
      residual_cfo_refinement_hz: 5.79, receiver_tuned_center_hz: 1_709_687_500,
      tuned_signal_frequency_hz: 1_710_051_650.85, accuracy: .75, rms_evm: .7,
      frame_count: 6, noise_variance: .02,
    }],
  },
  doppler: {
    state: "partial", slope_hz_per_s: -4000, baseband_cfo_at_reference_hz: 225_000,
    receiver_tuned_center_hz: 1_709_687_500, tuned_signal_frequency_at_reference_hz: 1_709_912_500,
    frequency_span_hz: 80000,
    correlation: .99, residual_rms_hz: 300, point_count: 7, motion_class: "dynamic",
    confidence: "candidate", tle_candidate: null, association_status: "unavailable",
  },
  stream_analyses: [],
  stage_matrix: null,
  provenance: { analysis_run_id: "run-test", pipeline_release: "analysis-test", generated_at: "2026-08-19T00:00:01Z", config_digest: "b".repeat(64), recording_digest: "a".repeat(64), limitation_codes: ["candidate-only"] },
  products: ["waterfall", "overlays"].map((kind) => ({
    schema_version: 1 as const, product_id: `product-${kind}`, session_id: "test-session",
    analysis_run_id: "run-test", kind: kind as "waterfall" | "overlays", status: "complete" as const,
    content_type: "application/json" as const, artifact_path: `/srv/bulk/${kind}.json`,
    byte_count: 100, sha256: "d".repeat(64), coverage: analysis.coverage, summary: {},
  })),
};

const pairedDetail: RecordingDetailV1 = {
  ...detail,
  radios: [
    detail.radios[0],
    { ...detail.radios[0], radio_id: "radio-test-b", serial: "serial-test-b" },
  ],
  products: ["stream-a", "stream-b"].flatMap((scope) =>
    ["waterfall", "overlays"].map((kind) => ({
      ...detail.products[0],
      product_id: `product-${kind}-${scope}`,
      kind: kind as "waterfall" | "overlays",
      artifact_path: `/srv/bulk/${kind}-${scope}.json`,
      summary: { scope_key: scope },
    })),
  ),
  stream_analyses: [
    {
      scope_key: "stream-a", radio_id: "radio-test", receiver_labels: ["rx0", "rx1"],
      is_primary: true, detection: detail.detection, whole_dwell: detail.whole_dwell,
      qam: detail.qam, doppler: detail.doppler,
    },
    {
      scope_key: "stream-b", radio_id: "radio-test-b", receiver_labels: ["rx0", "rx1"],
      is_primary: false,
      detection: { ...detail.detection, state: "none", known_pilot_candidate: false, qin_score: null, control_score: null, reason: "No candidate on stream-b" },
      whole_dwell: { ...detail.whole_dwell, candidate_count: 0, returned_candidate_count: 0, candidates: [], confidence: "insufficient", confidence_reason: "No candidate on stream-b" },
      qam: { ...detail.qam, state: "no_result", combined_accuracy: null, receiver_accuracy: [], rms_evm: null, frame_count: 0, receiver_metrics: [] },
      doppler: { ...detail.doppler, state: "no_result", slope_hz_per_s: null, baseband_cfo_at_reference_hz: null, tuned_signal_frequency_at_reference_hz: null, frequency_span_hz: null, residual_rms_hz: null, point_count: 0, motion_class: "indeterminate" },
    },
  ],
};

const pairedRadioSetup = {
  schema_version: 2 as const,
  session_id: "test-session",
  radios: [
    {
      schema_version: 2 as const, radio_id: "radio-test", radio_index: 0,
      applied_if_center_frequency_hz: 1_440_312_500,
      target_rf_center_frequency_hz: 11_190_312_500,
      applied_bandwidth_hz: 2_500_000, applied_sample_rate_hz: 2_500_000,
      gain_mode: "slow_attack" as const,
      starlink_channel: "ch2", starlink_edge: "upper" as const,
      firmware_version: "0.39-radio-a",
    },
    {
      schema_version: 2 as const, radio_id: "radio-test-b", radio_index: 1,
      applied_if_center_frequency_hz: 1_209_687_500,
      target_rf_center_frequency_hz: 10_959_687_500,
      applied_bandwidth_hz: 2_500_000, applied_sample_rate_hz: 2_500_000,
      gain_mode: "manual" as const,
      starlink_channel: "ch2", starlink_edge: "lower" as const,
      firmware_version: null,
    },
  ],
};

const status: SystemStatusV1 = {
  schema_version: 1,
  generated_at: "2026-08-19T00:00:00Z",
  storage: { total_bytes: 100, used_bytes: 26, used_fraction: .26, retention_high_watermark: .7, retention_low_watermark: .65, admission_state: "open" },
  backlog: { queued: 3, running: 2, failed: 0, oldest_queued_seconds: 4 },
  api_mode: "read_only",
};

describe("Observation Console", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/");
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const path = new URL(url, "http://localhost").pathname;
      if (path === "/api/v1/fast-scans/automatic") {
        return new Response(JSON.stringify({ items: [] }));
      }
      if (path.startsWith("/api/v3/scanner/adaptive-sessions")
          || path.startsWith("/api/v2/scanner/adaptive-sessions")) {
        return { ok: false, status: 404, json: async () => null } as Response;
      }
      if (path === "/api/v1/scanner/adaptive-sessions") {
        return { ok: true, status: 200, json: async () => adaptivePageFixture() } as Response;
      }
      if (path === "/api/v1/scanner/adaptive-sessions/adaptive-test") {
        return { ok: true, status: 200, json: async () => adaptiveDetailFixture() } as Response;
      }
      const payload = path === "/api/v1/capture-control" ? {
        schema_version: 1, generation: 0, desired_state: "running", observed_state: "running",
        changed_utc_ns: 1_787_280_000_000_000_000, operator_id: "system", reason: "ready",
      } : path === "/api/v1/capture-control/stop" && init?.method === "POST" ? {
        schema_version: 1, generation: 1, desired_state: "paused", observed_state: "pausing",
        changed_utc_ns: 1_787_280_001_000_000_000, operator_id: "web-ui", reason: "operator pause",
      } : path === "/api/v1/capture-control/start" && init?.method === "POST" ? {
        schema_version: 1, generation: 2, desired_state: "running", observed_state: "running",
        changed_utc_ns: 1_787_280_002_000_000_000, operator_id: "web-ui", reason: "operator start",
      } : path === "/api/v2/control/status" ? {
        schema_version: 2,
        standard_reprocess_enabled: true,
        research_reprocess_enabled: true,
      } : path.endsWith("/reprocess") ? {
        schema_version: 1,
        session_id: "test-session",
        run_id: `reprocess-${"a".repeat(32)}`,
        pipeline_release_id: "a".repeat(40),
        previous_current_run_id: "run-test",
        queued_job_count: 7,
        state: "queued",
      } : path.endsWith("/radio-setup") ? pairedRadioSetup
        : path === "/api/v3/scanner/reports" ? {
          schema_version: 3, cursor: 0, limit: 20, total: 1, next_cursor: null,
          items: [{
            schema_version: 3,
            scanned_at: "2026-08-21T00:00:01Z",
            report: scannerReport,
          }],
        }
        : path === "/api/v3/scanner/analyses" ? {
          schema_version: 3, cursor: 0, limit: 20, total: 2, next_cursor: null,
          items: [
            {
              schema_version: 3, captured_at: "2026-08-21T00:00:01Z", published_at: "2026-08-21T02:00:00Z",
              scan_id: scannerReport.scan_id,
              analysis_id: "standard-scan-analysis-pilot-plots-v1",
              report: scannerReport,
            },
            {
              schema_version: 3, captured_at: "2026-08-20T23:00:01Z", published_at: "2026-08-21T01:00:00Z",
              scan_id: "scan-older", analysis_id: "standard-scan-analysis-stitched-v2",
              report: { ...scannerReport, scan_id: "scan-older" },
            },
          ],
        }
        : path === "/api/v4/scanner/persistent-sessions" ? persistentHopHistory
        : path === `/api/v4/scanner/persistent-sessions/${persistentHopCapture.session_id}` ? persistentHopDetail
        : path === "/api/v1/acquisition-queue" ? acquisitionQueue
        : path === "/api/v1/queue" ? activeQueue
        : url.includes("/content") ? {
        schema_version: 1, product_id: url.includes("overlays") ? "product-overlays" : "product-waterfall",
        analysis_run_id: "run-test", kind: url.includes("overlays") ? "overlays" : "waterfall",
        source_point_count: 1, returned_point_count: 1, truncated: false,
        points: [{ x: .002, y: 225000, value: .38 }], metadata: { run_id: "run-test", frequency_unit: "Hz" },
      } : url.includes("/status") ? status : url.includes("test-session") ? pairedDetail : summary;
      return new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.history.replaceState(null, "", "/");
  });

  it("opens a linked minute burst and retains access to the existing scan views", async () => {
    const burst = "20261129T180103Z-01";
    window.history.replaceState(null, "", "/?view=minute-bursts&burst=" + burst);
    const normalFetch = fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path === "/api/v1/minute-bursts") return Response.json({items: [], schedule: {active: true}});
      if (path === "/api/v1/minute-bursts/" + burst) {
        return Response.json({id: burst, status: "pending_analysis", scheduled_utc_ns: 1});
      }
      return normalFetch(input, init);
    }));
    render(<App />);
    expect(await screen.findByRole("heading", {name: "Minute bursts"})).toBeInTheDocument();
    expect(screen.getByRole("button", {name: "Minute bursts"})).toHaveAttribute("aria-current", "page");
    fireEvent.click(screen.getByRole("button", {name: "Adaptive scans"}));
    expect(screen.getByRole("button", {name: "Adaptive scans"})).toHaveAttribute("aria-current", "page");
    expect(new URLSearchParams(window.location.search).has("burst")).toBe(false);
  });

  it("opens a linked scan outside the history page and preserves its URL", async () => {
    window.history.replaceState(null, "", "/?keep=yes&scan_id=older-scan#results");
    const normalFetch = fetch as ReturnType<typeof vi.fn>;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (new URL(String(input), "http://localhost").pathname === "/api/v1/scanner/adaptive-sessions/older-scan") {
        const detail = adaptiveDetailFixture();
        return new Response(JSON.stringify({ ...detail, capture: { ...detail.capture, session_id: "older-scan" } }));
      }
      return normalFetch(input, init);
    }));
    render(<App />);
    await screen.findByRole("heading", { name: "Actual channel visits" });
    await screen.findByRole("table", { name: "Unified scan history" });
    expect(screen.getByRole("link", { name: "Link to this scan" })).toHaveAttribute("href", expect.stringContaining("scan_id=older-scan"));
    expect(window.location.search).toBe("?keep=yes&scan_id=older-scan");
    fireEvent.click(screen.getByRole("button", { name: /adaptive-test/ }));
    await waitFor(() => expect(window.location.search).toBe("?keep=yes&scan_id=adaptive-test"));
    expect(window.location.hash).toBe("#results");
    fireEvent.click(screen.getByRole("button", { name: "Legacy scans" }));
    await screen.findByRole("heading", { name: "Starlink channel scans" });
    window.history.back();
    await waitFor(() => expect(screen.getByRole("link", { name: "Link to this scan" })).toHaveAttribute("href", expect.stringContaining("scan_id=older-scan")));
    expect(screen.getByRole("button", { name: "Adaptive scans" })).toHaveAttribute("aria-current", "page");
    window.history.forward();
    await waitFor(() => expect(screen.getByRole("link", { name: "Link to this scan" })).toHaveAttribute("href", expect.stringContaining("scan_id=adaptive-test")));
  });

  it("keeps an unavailable linked scan selected rather than replacing it with the newest", async () => {
    window.history.replaceState(null, "", "/?scan_id=missing-scan");
    const normalFetch = fetch as ReturnType<typeof vi.fn>;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).includes("/adaptive-sessions/missing-scan")) return new Response(null, { status: 404 });
      return normalFetch(input, init);
    }));
    render(<App />);
    await screen.findByRole("alert");
    await screen.findByRole("table", { name: "Unified scan history" });
    expect(window.location.search).toBe("?scan_id=missing-scan");
    expect(screen.queryByRole("heading", { name: "Actual channel visits" })).not.toBeInTheDocument();
  });

  it("opens adaptive scans by default and keeps fixed scans on the legacy page", async () => {
    render(<App />);
    expect(screen.getByRole("button", { name: "Adaptive scans" })).toHaveAttribute("aria-current", "page");
    expect(await screen.findByRole("table", { name: "Unified scan history" })).toBeInTheDocument();
    await screen.findByRole("heading", { name: "Actual channel visits" });
    expect(screen.getByText("53 / 54")).toBeInTheDocument();
    expect(new URLSearchParams(window.location.search).get("scan_id")).toBe("adaptive-test");
    expect(screen.queryByRole("table", { name: "Persistent hop history" })).not.toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Scanner history" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Legacy scans" }));
    expect(await screen.findByRole("heading", { name: "Starlink channel scans" })).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Unified scan history" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: new RegExp(persistentHopCapture.session_id) }));
    await screen.findByRole("heading", { name: "300-second channel scan" });
    expect(screen.queryByRole("heading", { name: "Actual channel visits" })).not.toBeInTheDocument();
  });

  it("shows physical RX1 without requesting the disabled radio classifier for a fixed 10 MS/s scan", async () => {
    const normalFetch = fetch as ReturnType<typeof vi.fn>;
    const capture = {
      ...persistentHopCapture, schema_version: 2, sample_rate_hz: 10000000,
      bandwidth_hz: 10000000, receiver_ids: [1], profile_id: "single-rx-random-10m-300s-v1",
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path === "/api/v4/scanner/persistent-sessions") {
        return new Response(JSON.stringify({ ...persistentHopHistory, schema_version: 4,
          items: [{ ...persistentHopHistory.items[0], schema_version: 4, capture }] }));
      }
      if (path === `/api/v4/scanner/persistent-sessions/${capture.session_id}`) {
        return new Response(JSON.stringify({ ...persistentHopDetail, schema_version: 3, capture }));
      }
      return normalFetch(input, init);
    }));
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Legacy scans" }));
    fireEvent.click(await screen.findByRole("button", { name: new RegExp(capture.session_id) }));
    expect(await screen.findByText("RX1 · held for this scan")).toBeInTheDocument();
    expect(screen.getByLabelText("Persistent hop summary")).toHaveTextContent("10.0 MS/s · 10.0 MHz");
    expect(screen.queryByText(/Loading radio-side GLRT evidence/)).not.toBeInTheDocument();
    expect((fetch as ReturnType<typeof vi.fn>).mock.calls.some(([input]) =>
      new URL(String(input), "http://localhost").pathname.endsWith(`/${capture.session_id}/glrt`)
    )).toBe(false);
  });

  it("stops and starts capture with explicit accessible controls", async () => {
    render(<App />);
    expect(await screen.findByText("Capture running")).toBeInTheDocument();
    const start = screen.getByRole("button", { name: "Start capture" });
    const stop = screen.getByRole("button", { name: "Stop capture" });
    expect(start).toBeDisabled();
    expect(stop).toBeEnabled();

    fireEvent.click(stop);

    expect(await screen.findByText("Capture stopping")).toBeInTheDocument();
    expect(start).toBeEnabled();
    expect(stop).toBeDisabled();
    fireEvent.click(start);
    expect(await screen.findByText("Capture running")).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/capture-control/stop",
      expect.objectContaining({ method: "POST" }),
    );
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/capture-control/start",
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("loads legacy recording detail only when the recordings view is opened", async () => {
    render(<App />);
    await waitFor(() => expect(fetch).toHaveBeenCalledWith(
      expect.stringContaining("include_test=true"), expect.anything()));
    expect(fetch).not.toHaveBeenCalledWith("/api/v1/recordings/test-session", expect.anything());
    fireEvent.click(screen.getByRole("button", { name: "Recordings" }));
    expect(await screen.findByText("Acquisition geometry")).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith("/api/v1/recordings/test-session", expect.anything());
  });

  it("directs fast-scan catalogue entries to scans without requesting legacy detail", async () => {
    const normalFetch = fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (new URL(String(input), "http://localhost").pathname === "/api/v1/recordings") {
        return new Response(JSON.stringify({ ...summary, items: [{ ...summary.items[0],
          session_id: "fast-missing-legacy-detail", tags: ["fast-scan"] }] }));
      }
      return normalFetch(input, init);
    }));
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Recordings" }));
    expect(await screen.findByRole("heading", { name: "Fast scan results" })).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalledWith("/api/v1/recordings/fast-missing-legacy-detail", expect.anything());
    fireEvent.click(screen.getByRole("button", { name: "View scans" }));
    expect(screen.queryByRole("heading", { name: "Fast scan results" })).not.toBeInTheDocument();
  });

  it("queues a new analysis while retaining the current result", async () => {
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Recordings" }));
    expect(screen.getByText("Observation Console")).toBeInTheDocument();
    const navigationLabels = [
      ...screen.getByRole("navigation", { name: "Primary views" }).querySelectorAll("button"),
    ].map((button) => button.textContent);
    expect(navigationLabels.slice(-2)).toEqual(["Sky", "TLE"]);
    expect(await screen.findByText("Operator controls")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /WP11/i })).not.toBeInTheDocument();
    expect(screen.getByText("Current time")).toBeInTheDocument();
    expect(await screen.findByText(/since last recording/)).toBeInTheDocument();
    await screen.findAllByText("TEST pilot window");
    expect(await screen.findByText("Acquisition geometry")).toBeInTheDocument();
    expect(await screen.findByRole("table", { name: "Radio 0 captured setup" })).toHaveTextContent("1,440.3125 MHz");
    expect(screen.getByRole("table", { name: "Radio 0 captured setup" })).toHaveTextContent("11,190.3125 MHz");
    expect(screen.getByRole("table", { name: "Radio 0 captured setup" })).toHaveTextContent("Channel 2 · upper");
    expect(screen.getByRole("table", { name: "Radio 0 captured setup" })).toHaveTextContent("Slow-attack AGC");
    expect(screen.getByRole("table", { name: "Radio 0 captured setup" })).toHaveTextContent("0.39-radio-a");
    expect(screen.getByRole("table", { name: "Radio 1 captured setup" })).toHaveTextContent("1,209.6875 MHz");
    expect(screen.getByRole("table", { name: "Radio 1 captured setup" })).toHaveTextContent("10,959.6875 MHz");
    expect(screen.queryByText("Power & quality")).not.toBeInTheDocument();
    expect(screen.queryByText("Synchronized stream waterfalls")).not.toBeInTheDocument();
    expect(screen.queryByText("Whole-dwell candidate evidence")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Re-run analysis" }));
    expect(await screen.findByText(/7 jobs queued/)).toHaveTextContent(
      "The current output remains visible until this run seals",
    );
    expect(fetch).toHaveBeenCalledWith(
      "/api/v2/control/recordings/test-session/reprocess",
      expect.objectContaining({ method: "POST" }),
    );
    expect(screen.queryByRole("button", { name: /purge/i })).not.toBeInTheDocument();
  });

  it("shows exactly one captured setup table for a single-radio recording", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const path = new URL(url, "http://localhost").pathname;
      const payload = path === "/api/v2/control/status"
        ? { schema_version: 2, standard_reprocess_enabled: true, research_reprocess_enabled: true }
        : path.endsWith("/radio-setup")
          ? { ...pairedRadioSetup, radios: [pairedRadioSetup.radios[0]] }
          : url.includes("/status")
            ? status
            : url.includes("test-session")
              ? detail
              : summary;
      return new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
    }));

    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Recordings" }));
    expect(await screen.findByRole("table", { name: "Radio 0 captured setup" })).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Radio 1 captured setup" })).not.toBeInTheDocument();
  });

  it("loudly reports capture continuity gaps and shows the radio count", async () => {
    const degradedDetail: RecordingDetailV1 = {
      ...detail,
      capture_health: "partial",
      radios: [{
        ...detail.radios[0],
        state: "partial",
        sample_loss_observable: true,
        continuity_gaps: 2,
        continuity_missing_samples: 250_000,
        continuity_missing_seconds: 0.1,
        continuity_overflows: 1,
        metadata_abi_version: 1,
        kernel_buffers: 8,
        queue_capacity_refills: 32,
        queue_high_water_refills: 3,
      }],
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const path = new URL(url, "http://localhost").pathname;
      const payload = path === "/api/v2/control/status"
        ? { schema_version: 2, standard_reprocess_enabled: true, research_reprocess_enabled: true }
        : path.endsWith("/radio-setup")
          ? pairedRadioSetup
          : url.includes("/status")
            ? status
            : url.includes("test-session")
              ? degradedDetail
              : summary;
      return new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
    }));

    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Recordings" }));
    const alert = await screen.findByRole("alert", { name: "" });
    expect(alert).toHaveTextContent("Capture integrity degraded");
    expect(alert).toHaveTextContent("2 continuity gaps recorded on radio-test");
    expect(screen.getByText("2 gaps · 250,000 missing (100 ms)")).toBeInTheDocument();
    expect(screen.getByText("Overflow evidence").parentElement).toHaveTextContent("1");
    expect(screen.getByText("K=8 · queue 3/32")).toBeInTheDocument();
  });

  it("does not claim legacy host-indexed IQ is counter-contiguous", async () => {
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Recordings" }));
    expect(await screen.findAllByText("Unknown · no FPGA counter")).toHaveLength(2);
  });

  it("loudly reports counter gaps and overflow on a queue-rejected refill", async () => {
    const degradedDetail: RecordingDetailV1 = {
      ...detail,
      capture_health: "partial",
      radios: [{
        ...detail.radios[0],
        state: "partial",
        enqueue_failures: 1,
        terminal_rejected_gaps: 1,
        terminal_rejected_missing_samples: 4,
        terminal_rejected_overflows: 1,
      }],
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const path = new URL(url, "http://localhost").pathname;
      const payload = path === "/api/v2/control/status"
        ? { schema_version: 2, standard_reprocess_enabled: true, research_reprocess_enabled: true }
        : path.endsWith("/radio-setup")
          ? pairedRadioSetup
          : url.includes("/status")
            ? status
            : url.includes("test-session")
              ? degradedDetail
              : summary;
      return new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
    }));

    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Recordings" }));
    const alert = await screen.findByRole("alert", { name: "" });
    expect(alert).toHaveTextContent("1 storage-queue refill was rejected on radio-test");
    expect(alert).toHaveTextContent("4 additional missing device samples and 1 overflow flag");
    expect(screen.getByText("1 refill")).toBeInTheDocument();
    expect(screen.getByText("4 missing samples · overflow")).toBeInTheDocument();
  });

  it("sends filters through the read query", async () => {
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Recordings" }));
    const search = screen.getByRole("searchbox", { name: "Search recordings" });
    fireEvent.change(search, { target: { value: "pilot" } });
    await waitFor(() => {
      expect(fetch).toHaveBeenCalledWith(expect.stringContaining("query=pilot"), expect.anything());
    });
  });

  it("shows bounded active and queued work with recording and radio identity", async () => {
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Queue" }));
    expect(await screen.findByRole("heading", { name: "Active and queued jobs" })).toBeInTheDocument();
    expect(screen.getAllByText("1 active · 1 queued")).toHaveLength(2);
    expect(screen.getAllByText("capture-live")).toHaveLength(2);
    expect(screen.getByRole("table", { name: "Acquisition operations" })).toHaveTextContent("scheduled_recording");
    expect(screen.getByRole("table", { name: "Acquisition operations" })).toHaveTextContent("scanner_sweep");
    expect(screen.getByText("radio-a")).toBeInTheDocument();
    expect(screen.getByText("stream-0 · RX1")).toBeInTheDocument();
    expect(screen.getByText("Both radios")).toBeInTheDocument();
    expect(screen.getByText("Search GLRT64, Symbolwise, and Anchor-8 pilot responses")).toBeInTheDocument();
    expect(screen.getByText("Active means a worker owns an unexpired lease. Lease activity advances with the worker heartbeat.")).toBeInTheDocument();
    const processing = screen.getByRole("table", { name: "Processing jobs" });
    expect(processing).toHaveTextContent("Heartbeat 0s ago");
    expect(processing).toHaveTextContent("Queued for 1m 0s");
  });

  it("shows scanner history and selects an exact report", async () => {
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Legacy scans" }));
    expect(await screen.findByRole("heading", { name: "Starlink channel scans" })).toBeInTheDocument();
    expect(screen.getByText("2 scans")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "300-second sessions" })).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "Persistent hop history" })).toHaveTextContent("scan-hop-2d0e49b94b3e4cdf");
    expect(screen.getByRole("table", { name: "Persistent hop history" })).toHaveTextContent("2.5 MS/s · 2.5 MHz BW · 2,288 visits");
    expect(screen.getByRole("table", { name: "Persistent hop history" })).toHaveTextContent("CH1L 286 · CH2L 286 · CH3L 286 · CH4L 286 · CH1U 286 · CH2U 286 · CH3U 286 · CH4U 286");
    expect(screen.getByRole("table", { name: "Persistent hop history" })).toHaveTextContent("90.9%");
    expect(screen.getByRole("table", { name: "Persistent hop history" })).toHaveTextContent("pending analysis");
    fireEvent.click(screen.getByRole("button", { name: /scan-hop-2d0e49b94b3e4cdf/ }));
    expect(await screen.findByRole("heading", { name: "300-second channel scan" })).toBeInTheDocument();
    expect(screen.getByText("Analysis is queued")).toBeInTheDocument();
    expect(screen.getByLabelText("Persistent hop summary")).toHaveTextContent("90.91%");
    expect(screen.queryByRole("img", { name: /Persistent-hop/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /scan-2d0e49b94b3e4cdf/ }));
    expect(screen.getAllByText("scan-2d0e49b94b3e4cdf")).toHaveLength(3);
    expect(screen.getByRole("table", { name: "Scanner history" })).toHaveTextContent("scan-older");
    expect(screen.getByRole("table", { name: "Selected scanner results" })).toHaveTextContent("CH4");
    expect(screen.getByRole("table", { name: "Selected scanner results" })).toHaveTextContent("125,000 Hz");
    expect(screen.getByRole("heading", { name: "Channel detections" })).toBeInTheDocument();
    expect(screen.getByText("Candidate-only GLRT64; no payload decoded")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /Stitched waterfall/ })).toHaveAttribute(
      "src",
      "/api/v1/scanner/analyses/scan-2d0e49b94b3e4cdf/standard-scan-analysis-pilot-plots-v1/waterfall.png",
    );
    expect(screen.queryByRole("img", { name: /GLRT64 response/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "GLRT64" }));
    expect(screen.getByRole("img", { name: /GLRT64 response/ })).toHaveAttribute(
      "src",
      "/api/v1/scanner/analyses/scan-2d0e49b94b3e4cdf/standard-scan-analysis-pilot-plots-v1/glrt64.png",
    );
    fireEvent.click(screen.getByRole("tab", { name: "Pilot phase / Doppler" }));
    expect(screen.getByRole("img", { name: /Pilot phase and Doppler analysis/ })).toHaveAttribute(
      "src",
      "/api/v1/scanner/analyses/scan-2d0e49b94b3e4cdf/standard-scan-analysis-pilot-plots-v1/pilot-doppler.png",
    );
    fireEvent.click(screen.getByRole("tab", { name: "Frame CFO / rate" }));
    expect(screen.getByRole("img", { name: /Frame CFO and carrier-rate tracking/ })).toHaveAttribute(
      "src",
      "/api/v1/scanner/analyses/scan-2d0e49b94b3e4cdf/standard-scan-analysis-pilot-plots-v1/pilot-carrier-tracking.png",
    );
    fireEvent.click(screen.getByRole("tab", { name: "Segment rates" }));
    expect(screen.getByRole("img", { name: /Doppler rates across pilot segment regions/ })).toHaveAttribute(
      "src",
      "/api/v1/scanner/analyses/scan-2d0e49b94b3e4cdf/standard-scan-analysis-pilot-plots-v1/pilot-segment-rates.png",
    );
    fireEvent.click(screen.getByRole("button", { name: /scan-older/ }));
    expect(screen.getByLabelText("Scanner summary")).toHaveTextContent("scan-older");
    expect(screen.queryByRole("tab", { name: "Pilot phase / Doppler" })).not.toBeInTheDocument();
  });

  it("opens sealed long-scan coverage, GLRT, and CFO artifacts", async () => {
    const normalFetch = fetch as ReturnType<typeof vi.fn>;
    const completeStatus = {
      ...persistentHopStatus,
      state: "complete" as const,
      analyzed_visits: persistentHopCapture.visit_count,
    };
    const completeHistory = {
      ...persistentHopHistory,
      items: [{
        ...persistentHopHistory.items[0],
        analysis: completeStatus,
        available_artifacts: ["coverage", "glrt64-response", "cfo-trajectories"],
      }],
    };
    const completeDetail = {
      ...persistentHopDetail,
      analysis: completeStatus,
      product: {
        schema_version: 2,
        analysis_id: "persistent-hop-fractional-glrt64-cfo-v2",
        session_id: persistentHopCapture.session_id,
        completed_at: "2026-09-03T03:00:00Z",
        sample_rate_hz: 2500000,
        bandwidth_hz: 2500000,
        configuration: {
          probe_ms: 20,
          probe_stride_ms: 120,
          glrt64_margin_gate: 0.025,
          maximum_acquisition_candidates: 8,
          timing_refinement: "circular-five-cell-log-parabola-plus-lanczos16-v1",
          decision_score: "fractional-epoch-conditioned-glrt64-v1",
          require_fractional_epoch_for_decision: true,
        },
        visit_count: persistentHopCapture.visit_count,
        sweep_count: 286,
        probe_count: 50_336,
        fractionally_scored_candidate_count: 4_000,
        passed_fractional_candidate_count: 1_400,
        fractionally_scored_best_count: 1_000,
        passed_fractional_best_count: 742,
        artifacts: [
          { name: "coverage", byte_count: 10_000, sha256: `sha256:${"1".repeat(64)}` },
          { name: "glrt64-response", byte_count: 20_000, sha256: `sha256:${"2".repeat(64)}` },
          { name: "cfo-trajectories", byte_count: 30_000, sha256: `sha256:${"3".repeat(64)}` },
        ],
      },
    };
    const trackingDetail = {
      schema_version: 1,
      status: {
        schema_version: 1,
        session_id: persistentHopCapture.session_id,
        analysis_id: "persistent-hop-causal-tle-tracking-v1",
        state: "complete",
        phase: "complete",
        completed_groups: 1,
        total_groups: 1,
        updated_at: "2026-09-03T03:01:00Z",
        failure_summary: null,
      },
      product: {
        schema_version: 1,
        session_id: persistentHopCapture.session_id,
        terminal_outcome: "complete",
        terminal_reasons: [],
        observer_site: { label: "Spinnaker, Sausalito", latitude_deg: 37.8, longitude_deg: -122.4, altitude_m: -29 },
        tle_snapshot: { provider: "space-track", collected_utc_ns: 1_788_400_000_000_000_000, digest: `sha256:${"4".repeat(64)}`, object_count: 8_000 },
        input_probe_count: 4_000,
        nonoverlapping_probe_count: 4_000,
        passing_fractional_candidate_count: 1_000,
        projected_candidate_count: 1_000,
        trajectory_hypothesis_count: 1,
        physical_group_count: 1,
        tle_matching_group_limit: 4,
        tle_matching_attempted_group_count: 1,
        unscored_physical_group_count: 0,
        tracklets: [],
        tle_candidates: [{
          hypothesis_rank: 1,
          physical_group_id: `sha256:${"5".repeat(64)}`,
          tracklet_ids: [`sha256:${"6".repeat(64)}`],
          source_observation_count: 128,
          support_span_s: 287.4,
          nominal_candidate_count: 48,
          leading_catalog_number: 44714,
          selected_tau_s: 0,
          training_leader_heldout_rank: 1,
          leading_candidate_persisted_on_heldout: true,
          abstention_recommended: false,
          abstention_reasons: [],
          candidate_only: true,
          identity_claimed: false,
        }],
        artifact: { name: "trajectory-tle", byte_count: 20_000, sha256: `sha256:${"7".repeat(64)}` },
        candidate_only: true,
        identity_claimed: false,
      },
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path === "/api/v4/scanner/persistent-sessions") {
        return new Response(JSON.stringify(completeHistory), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (path === `/api/v4/scanner/persistent-sessions/${persistentHopCapture.session_id}`) {
        return new Response(JSON.stringify(completeDetail), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (path === `/api/v4/scanner/persistent-sessions/${persistentHopCapture.session_id}/tracking`) {
        return new Response(JSON.stringify(trackingDetail), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return normalFetch(input, init);
    }));

    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Legacy scans" }));
    fireEvent.click(await screen.findByRole("button", { name: /scan-hop-2d0e49b94b3e4cdf/ }));

    expect(await screen.findByRole("img", { name: /Persistent-hop capture coverage/ })).toHaveAttribute(
      "src",
      "/api/v3/scanner/persistent-sessions/scan-hop-2d0e49b94b3e4cdf/coverage.png",
    );
    fireEvent.click(screen.getByRole("tab", { name: "GLRT64 vs time" }));
    expect(screen.getByRole("img", { name: /GLRT64 response over time/ })).toHaveAttribute(
      "src",
      "/api/v3/scanner/persistent-sessions/scan-hop-2d0e49b94b3e4cdf/glrt64-response.png",
    );
    fireEvent.click(screen.getByRole("tab", { name: "CFO vs time" }));
    expect(screen.getByRole("img", { name: /CFO windows over time/ })).toHaveAttribute(
      "src",
      "/api/v3/scanner/persistent-sessions/scan-hop-2d0e49b94b3e4cdf/cfo-trajectories.png",
    );
    expect(screen.getByText(/50,336 receiver\/probe evaluations/)).toBeInTheDocument();
    expect(await screen.findByText("NORAD 44714")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /Cross-channel Doppler trajectories/ })).toHaveAttribute(
      "src",
      "/api/v4/scanner/persistent-sessions/scan-hop-2d0e49b94b3e4cdf/trajectory-tle.png",
    );
  });

  it("loudly exposes an immutable all-target scanner capture failure", async () => {
    const normalFetch = fetch as ReturnType<typeof vi.fn>;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path === "/api/v3/scanner/reports") {
        return new Response(JSON.stringify({
          schema_version: 3, cursor: 0, limit: 20, total: 1, next_cursor: null,
          items: [{
            schema_version: 3,
            scanned_at: "2026-08-21T00:01:00Z",
            report: {
              ...scannerReport,
              schema_version: 3,
              kind: "starlink_scanner_report_v3",
              scan_id: "scan-all-targets-failed",
              continuity_observable: false,
              close_failure: null,
              continuity_evidence: scannerReport.results.map((_result, targetIndex) => ({
                schema_version: 1,
                status: "capture_failed",
                target_index: targetIndex,
                continuity_observable: false,
                within_frame_continuity: "unavailable_capture_failed",
                cross_frame_continuity: "not_applicable_retune_boundary",
                missing_samples_before: 0,
                overflow_observed: false,
                reason: "PlutoScannerError: metadata unavailable",
              })),
              results: scannerReport.results.map((result) => ({
                ...result,
                decision: "inconclusive",
                actual_if_center_hz: null,
                best_margin: null,
                first_detection: null,
                reason: "PlutoScannerError: metadata unavailable",
              })),
            },
          }],
        }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return normalFetch(input, init);
    }));

    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Legacy scans" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Scanner capture failure · scan-all-targets-failed");
    expect(alert).toHaveTextContent("No scanner target produced metadata-attested IQ");
    expect(fetch).toHaveBeenCalledWith(
      "/api/v3/scanner/reports?cursor=0&limit=20",
      expect.anything(),
    );
  });

  it("does not misclassify an attested no-signal scan as capture failure", async () => {
    const normalFetch = fetch as ReturnType<typeof vi.fn>;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path === "/api/v3/scanner/reports") {
        return new Response(JSON.stringify({
          schema_version: 3, cursor: 0, limit: 20, total: 1, next_cursor: null,
          items: [{
            schema_version: 3,
            scanned_at: "2026-08-21T00:01:00Z",
            report: {
              ...scannerReport,
              schema_version: 2,
              kind: "starlink_scanner_report_v2",
              scan_id: "scan-attested-no-signal",
              continuity_observable: true,
              retune_boundaries_are_discontinuous: true,
              configuration: {
                ...scannerReport.configuration,
                schema_version: 2,
                kernel_buffers: 8,
                tuning_settle_us: 2_000,
                require_device_metadata: true,
                reset_receive_buffer_before_each_target: true,
              },
              continuity_evidence: scannerReport.results.map((_result, targetIndex) => ({
                schema_version: 1,
                status: "attested",
                target_index: targetIndex,
                metadata_abi_version: 1,
                stream_id: targetIndex + 1,
                stream_generation: String(targetIndex + 1),
                buffer_sequence: 0,
                source_sequence: 0,
                first_sample_sequence: targetIndex * 2_000,
                last_sample_sequence_exclusive: (targetIndex + 1) * 2_000,
                device_sample_counter: targetIndex * 2_000,
                device_sample_counter_end_exclusive: (targetIndex + 1) * 2_000,
                metadata_flags: 0,
                sample_time_realtime_start_ns: 1_000_000_000 + targetIndex * 1_000_000,
                sample_time_realtime_end_ns: 1_001_000_000 + targetIndex * 1_000_000,
                sample_time_monotonic_start_ns: 2_000_000_000 + targetIndex * 1_000_000,
                sample_time_monotonic_end_ns: 2_001_000_000 + targetIndex * 1_000_000,
                sample_time_uncertainty_ns: 25_000,
                kernel_buffers_requested: 8,
                kernel_buffers_readback: 8,
                reset_episode: targetIndex + 1,
                missing_samples_before: 0,
                overflow_observed: false,
                continuity_observable: true,
                within_frame_continuity: "proven_within_returned_buffer",
                cross_frame_continuity: "not_applicable_retune_boundary",
                reason: "metadata-attested capture",
              })),
              results: scannerReport.results.map((result) => ({
                ...result,
                decision: "inconclusive",
                best_margin: null,
                first_detection: null,
                reason: "no supported signal",
              })),
            },
          }],
        }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return normalFetch(input, init);
    }));

    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Legacy scans" }));

    expect(await screen.findByRole("heading", { name: "Starlink channel scans" })).toBeInTheDocument();
    expect(screen.queryByText(/Scanner capture failure/)).not.toBeInTheDocument();
  });

  it("keeps current-run stage completion collapsed after removing legacy scientific panels", async () => {
    const template = detail.whole_dwell.candidates[0];
    const candidates = Array.from({ length: 25 }, (_, index) => ({
      ...template,
      candidate_id: `candidate-${String(index + 1).padStart(2, "0")}`,
      receiver_key: String(index % 2),
      time_s: index === 24 ? 1.513484 : index * 2,
      baseband_cfo_hz: index === 24 ? 253_443.36 : 200_000 + index * 4_000,
      margin: index === 24 ? .999 : index / 100,
    }));
    const largeDetail: RecordingDetailV1 = {
      ...detail,
      duration_seconds: 60,
      profile: { ...detail.profile, dwell_seconds: 60 },
      whole_dwell: {
        ...detail.whole_dwell,
        candidate_count: 256,
        returned_candidate_count: candidates.length,
        candidate_lineage_truncated: true,
        candidates,
      },
      stage_matrix: {
        analysis_run_id: "run-test",
        source_stage_count: 2,
        returned_stage_count: 2,
        truncated: false,
        stages: [
          { job_id: 1, stage_key: "sparse-survey", scope_key: "primary", state: "succeeded", outcome: "complete" },
          { job_id: 2, stage_key: "qam-handoff", scope_key: "primary", state: "failed", outcome: "insufficient_data" },
        ],
      },
      products: detail.products.map((product) => ({ ...product, summary: { scope_key: "primary" } })),
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const path = new URL(url, "http://localhost").pathname;
      const payload = url.includes("/content") ? {
        schema_version: 1,
        product_id: url.includes("overlays") ? "product-overlays" : "product-waterfall",
        analysis_run_id: "run-test",
        kind: url.includes("overlays") ? "overlays" : "waterfall",
        source_point_count: 3,
        returned_point_count: 3,
        truncated: false,
        points: [
          { x: 0, y: 200_000, value: .1 },
          { x: 1.513484, y: 253_443.36, value: .999 },
          { x: 60, y: 300_000, value: .2 },
        ],
        metadata: { frequency_unit: "Hz" },
      } : path.endsWith("/radio-setup") ? pairedRadioSetup
        : url.includes("/status") ? status : url.includes("test-session") ? largeDetail : summary;
      return new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
    }));

    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Recordings" }));
    expect(await screen.findByText("Acquisition geometry")).toBeInTheDocument();
    const stageMatrix = screen.getByLabelText("Standard stage completion matrix");
    expect(stageMatrix).not.toHaveAttribute("open");
    expect(stageMatrix).toHaveTextContent("sparse-survey");
    expect(stageMatrix).toHaveTextContent("insufficient data");
    expect(screen.queryByLabelText("Candidate accounting")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Candidate overlay plot")).not.toBeInTheDocument();
  });

});
