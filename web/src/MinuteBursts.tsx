import { useEffect, useState } from "react";
import {decibels, MinuteQuality, type BurstQuality} from "./MinuteQuality";
import {MinuteMotion, type MotionClock, type MotionSummary} from "./MinuteMotion";
import {MinuteVelocity, type VelocityClock, type VelocitySummary} from "./MinuteVelocity";
import {MinuteRecovery, type RecoverySummary} from "./MinuteRecovery";
import {MinuteDonorContext, type DonorContext} from "./MinuteDonorContext";
import {MinuteFullsamp, type FullsampSummary} from "./MinuteFullsamp";
import {fullDuration, MinuteProfile, xyzTuning, type Profile} from "./MinuteProfile";
import {MinuteBitSupport, type ZBitMasks} from "./MinuteBitSupport";
import {MinuteByteOffsets, type ByteOffsets} from "./MinuteByteOffsets";
import {MinuteDecisionAudit, type DecisionAudit} from "./MinuteDecisionAudit";
import {MinuteGroundTracks, type GroundTracks} from "./MinuteGroundTracks";
import {MinuteLosMotion, type LosMetrics} from "./MinuteLosMotion";
import {MinuteFallback} from "./MinuteFallback";
import "./minute-bursts.css";

const base = "/api/v1/minute-bursts";
const diagnosticPlots = [
  ["full--fullsamp07-selection.png", "FULLSAMP07 trajectory selection and XYZ agreement"],
  ["full--fullsamp06-fallback.png", "FULLSAMP06 added frames and bits"],
  ["full--xyz-decision-audit.png", "XYZ decision audit"],
  ["full--fullsamp05-fusion.png", "Upper-sign fusion"],
  ["full--fullsamp05-motion.png", "Motion signs"],
  ["full--fullsamp05-windows.png", "Window sizes and overlap"],
  ["full--fullsamp05-peers.png", "Overlapping clocks"],
  ["full--fullsamp05-layout.png", "Record layout and band"],
  ["full--fullsamp05-assignment.png", "Frame-start assignment"],
  ["full--fullsamp04-timing.png", "Added frame starts"],
  ["full--fullsamp04-confidence.png", "Bit confidence and coverage"],
  ["full--fullsamp04-direct.png", "Direct XYZ signs"],
  ["full--signal-visibility.png", "Signal visibility"],
  ["full--models-and-orbit.png", "Velocity and drift"],
  ["full--curvature-vs-fleet.png", "Timing and fleet acceleration"],
  ["full--carrier-doppler.png", "CFO and Doppler"],
  ["full--frame-stretch.png", "Frame stretch"],
  ["buffer-timeline.png", "Buffer timeline"],
] as const;
type Row = {
  id: string; scheduled_utc_ns: number; status: string; attempts: number; message?: string | null;
  clock_count?: number; accepted_frames?: number; eligible_frames?: number; confirmed_ids?: number[]; stable_x_bits?: number;
  cycle_id?: string | null; window_index?: number | null; capture_mode?: string | null;
  channel?: number | null; planned_channel?: number | null;
  tuning?: string | null; planned_tuning?: string | null; actual_if_hz?: number | null; planned_if_hz?: number | null;
  rf_bandwidth_hz?: number | null; planned_rf_bandwidth_hz?: number | null;
  gain_mode?: string | null; manual_gain_db?: number | null;
  planned_gain_mode?: string | null; planned_manual_gain_db?: number | null;
  previous_gap_samples?: number | null; previous_gap_host_bracket_ns?: [number,number] | null;
  quality?: BurstQuality | null;
  xy_motion?: MotionSummary;
  velocity_prior?: VelocitySummary;
  recovery?: RecoverySummary;
  fullsamp?: FullsampSummary;
  profile?: Profile;
};
type PacingCheck = {
  checked_utc_ns: number; status: "admitted" | "deferred"; reasons: string[];
  unpublished: number; pending: number; analyzing: number; retry_delayed: number; retry_ready: number;
  oldest_scheduled_age_s: number | null; max_analysis_age_s: number | null; max_unpublished: number | null;
  start_period_s?: number | null; max_running_age_s?: number | null;
  live_running?: number; unconfirmed_analyzing?: number;
  oldest_waiting_age_s?: number | null; oldest_running_age_s?: number | null;
};
type Schedule = {active: boolean; enabled: boolean; expires_utc_ns: number | null; last_analysis_pacing_check?: PacingCheck};
type Page = {items: Row[]; next_before: string | null; schedule: Schedule | null};
type Artifact = {name: string; label: string; kind: string};
type Clock = MotionClock & VelocityClock & {accepted_frames: number; eligible_frames: number;
  stable_bits: {bit: number; value: number}[]};
type Detail = Row & {
  los_metrics?: LosMetrics;
  ground_tracks?: GroundTracks;
  z_bit_masks?: ZBitMasks;
  xyz_byte_offsets?: ByteOffsets;
  xyz_decision_audit?: DecisionAudit;
  donor_context?: DonorContext;
  capture_state?: {attempts?: number; rejected_overflows?: number; gain_before_db?: number | null; gain_after_db?: number | null};
  report: {artifacts: Artifact[]; clocks: Clock[]; xy_motion?: MotionSummary; velocity_prior?: VelocitySummary; recovery?: RecoverySummary; fullsamp?: FullsampSummary} | null;
  recording: {sample_rate_hz: number; actual_if_hz: number; rf_bandwidth_hz: number; samples_per_rx: number;
    iq_bytes: number; gain_mode: string; science_files: string[]; witness_file: string} | null;
};
const states: Record<string, string> = {
  capturing: "Capturing", pending_analysis: "Awaiting analysis", analyzing: "Analyzing",
  analysis_failed: "Analysis failed", no_clock: "No frame clock", analyzed: "Analyzed",
  failed: "Capture failed", skipped: "Skipped", measured: "Measured", insufficient_data: "Insufficient payload evidence",
};
const localZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
const dateFormat = new Intl.DateTimeFormat(undefined, {timeZone: localZone, month: "short", day: "numeric", year: "numeric"});
const timeFormat = new Intl.DateTimeFormat(undefined, {timeZone: localZone, hour:"2-digit", minute:"2-digit", second:"2-digit", hourCycle:"h23"});
const time = (n: number) => timeFormat.format(new Date(n / 1e6));
const date = (n: number) => dateFormat.format(new Date(n / 1e6));

function gainLabel(mode?: string | null, manual?: number | null) {
  if (mode === "slow_attack") return "Slow AGC";
  if (mode === "manual") return manual == null ? "Manual" : `Manual ${manual} dB`;
  return mode ?? null;
}

function historyResult(row: Row) {
  if (row.recovery?.additional_clocks) return "Folded clock · corroborated";
  if (row.recovery?.status === "timing_only") return "Folded timing only";
  if (row.status === "no_clock" && row.quality?.seed_pairs != null) {
    return row.quality.seed_pairs > 0 ? "Pairs · no clock" : "No qualifying pairs";
  }
  return states[row.status] ?? row.status;
}

async function get<T>(url: string, signal: AbortSignal): Promise<T> {
  const r = await fetch(url, {signal, cache: "no-store"});
  if (!r.ok) throw new Error(`Minute burst request failed (${r.status})`);
  return r.json();
}

function usePublication<T>(url: string | null) {
  const [loaded, setLoaded] = useState<{url: string; data: T} | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    setError("");
    if (!url) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const path = url;
    async function refresh() {
      try {
        const data = await get<T>(path, controller.signal);
        if (!controller.signal.aborted) { setLoaded({url: path, data}); setError(""); }
      } catch (err) {
        if (!controller.signal.aborted) setError(String(err));
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(refresh, 10_000);
      }
    }
    void refresh();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [url]);
  return {data: loaded?.url === url ? loaded?.data : null, error};
}

export function MinuteBursts() {
  const [chosen, setChosen] = useState(() => new URLSearchParams(window.location.search).get("burst") ?? "");
  const [cursors, setCursors] = useState<string[]>([]);
  const cursor = cursors[cursors.length - 1];
  const {data: page, error: listError} = usePublication<Page>(`${base}?limit=30${cursor ? "&before=" + encodeURIComponent(cursor) : ""}`);
  const id = chosen || page?.items[0]?.id || "";
  const prefix = base + "/" + encodeURIComponent(id);
  const {data: detail, error: detailError} = usePublication<Detail>(id ? prefix : null);
  const [plot, setPlot] = useState("");
  const report = detail?.report;
  const images = report?.artifacts.filter(a => a.kind === "png") ?? [];
  const velocityClock = report?.clocks.find(c => c.velocity_prior?.status === "analyzed") ?? report?.clocks[0];
  const velocityPlot = velocityClock ? `clock-${String(velocityClock.clock).padStart(2,"0")}-velocity-bits.png` : "velocity-bits.png";
  const motionClock = report?.clocks.find(c => c.xy_motion?.status === "analyzed") ?? report?.clocks[0];
  const motionPlot = motionClock ? `clock-${String(motionClock.clock).padStart(2,"0")}-xy-motion.png` : "xy-motion.png";
  const primaryDiagnostic = detail?.profile?.views.full.status === "no_clock"
    ? "full--signal-visibility.png" : detail?.profile?.algorithm_name === "FULLSAMP07"
    ? "full--fullsamp07-selection.png" : detail?.profile?.algorithm_name === "FULLSAMP05"
    ? "full--fullsamp05-fusion.png" : detail?.profile?.algorithm_name === "FULLSAMP04"
    ? "full--fullsamp04-timing.png" : "full--models-and-orbit.png";
  const currentPlot = images.find(a => a.name === plot)
    ?? images.find(a => a.name === primaryDiagnostic)
    ?? images.find(a => a.name === detail?.profile?.algorithm_comparison?.bits_png)
    ?? images.find(a => a.name === "window-comparison.png")
    ?? images.find(a => a.name === report?.fullsamp?.bits_png)
    ?? images.find(a => a.name.endsWith("-recovery-bits.png"))
    ?? images.find(a => a.name === velocityPlot)
    ?? images.find(a => a.name === motionPlot)
    ?? images.find(a => a.name === "random-linear-fits.png") ?? images[0];
  const availableDiagnostics = diagnosticPlots.filter(([name]) => images.some(a => a.name === name));
  const schedule = page?.schedule;
  const pacing = schedule?.last_analysis_pacing_check;
  const attempts = detail?.capture_state?.attempts ?? detail?.attempts;
  const dropped = detail?.capture_state?.rejected_overflows;
  const actualGain = gainLabel(detail?.gain_mode ?? detail?.recording?.gain_mode, detail?.manual_gain_db);
  const plannedGain = gainLabel(detail?.planned_gain_mode, detail?.planned_manual_gain_db);
  const frequency = detail?.actual_if_hz ?? detail?.recording?.actual_if_hz ?? detail?.planned_if_hz;
  const verifiedTuning = xyzTuning(detail?.tuning ?? (detail?.profile?.views.full.duration_ms === 1000 ? detail.profile.tuning : null));
  const tuning = verifiedTuning ?? xyzTuning(detail?.planned_tuning);
  const bandwidth = detail?.rf_bandwidth_hz ?? detail?.recording?.rf_bandwidth_hz ?? detail?.planned_rf_bandwidth_hz;
  function select(value: string) {
    const loc = new URL(window.location.href);
    if (value) loc.searchParams.set("burst", value); else loc.searchParams.delete("burst");
    window.history.replaceState(window.history.state, "", loc);
    setChosen(value); setPlot("");
  }
  return <main className="minute-bursts">
    <header><div><h1>Minute bursts</h1><p>Rooftop · 60 MS/s · 3 bursts per cycle
      {pacing?.start_period_s != null && ` · Cycle starts at least ${pacing.start_period_s} s apart`}</p></div>
      {schedule && <p className="minute-schedule" role="status">{schedule.active
        ? (schedule.expires_utc_ns ? `Running until ${date(schedule.expires_utc_ns)} ${time(schedule.expires_utc_ns)} ${localZone}` : "Running until paused")
        : schedule.enabled ? "Schedule expired" : "Schedule paused"}</p>}</header>
    {pacing && <section className="minute-pacing" aria-label="Analysis queue at last capture check">
      <h3>{pacing.status === "deferred" ? "Triplet deferred at last check" : "Triplet admitted at last check"}
        {pacing.reasons.includes("insufficient_analysis_capacity") && " · queue limit"}
        {pacing.reasons.includes("oldest_unpublished_overdue") &&
          (pacing.max_running_age_s != null ? " · waiting analysis overdue" : " · overdue analysis")}
        {pacing.reasons.includes("oldest_running_overdue") && " · running analysis overdue"}</h3>
      <p><time dateTime={new Date(pacing.checked_utc_ns/1e6).toISOString()}>{date(pacing.checked_utc_ns)} {time(pacing.checked_utc_ns)} {localZone}</time>
        {" · "}{pacing.unpublished} unpublished · {pacing.pending} pending · {pacing.analyzing} analyzing
        {" · "}{pacing.retry_delayed + pacing.retry_ready} awaiting retry</p>
      <p>{pacing.max_unpublished != null && `Queue limit ${pacing.max_unpublished} including the next triplet. `}
        {pacing.max_running_age_s != null ? <>
          {pacing.live_running != null && `Confirmed running ${pacing.live_running}. `}
          {!!pacing.unconfirmed_analyzing && `Missing worker for ${pacing.unconfirmed_analyzing} marked analyzing. `}
          {pacing.oldest_waiting_age_s != null && `Oldest waiting burst ${pacing.oldest_waiting_age_s} s. `}
          {pacing.oldest_running_age_s != null && `Oldest running burst ${pacing.oldest_running_age_s} s. `}
          {pacing.max_analysis_age_s != null && `Waiting limit ${pacing.max_analysis_age_s} s. `}
          {`Running limit ${pacing.max_running_age_s} s. Both ages are measured from capture.`}
        </> : <>
          {pacing.oldest_scheduled_age_s != null && `Oldest unpublished burst ${pacing.oldest_scheduled_age_s} s. `}
          {pacing.max_analysis_age_s != null && `Age limit ${pacing.max_analysis_age_s} s.`}
        </>}</p>
    </section>}
    {listError && <p role="alert">{listError}</p>}
    <div className="minute-layout"><section className="minute-history"><h2>Capture history</h2>
      {page ? <>{page.items.length ? <><p className="minute-zone">{localZone}</p><div className="minute-table-scroll"><table>
        <thead><tr><th scope="col">Cycle / burst</th><th scope="col">Channel</th><th scope="col">Gain</th><th scope="col" title="Received ADC power in dB relative to full scale">Power<small>dBFS</small></th>
          <th scope="col" title="Estimated signal-to-interference-plus-noise ratio from held-out preambles and displaced controls. The residual also includes waveform mismatch.">Preamble<small>est. SINR, dB</small></th>
          <th scope="col" title="Candidate starts passing the preamble pair test">Seed<small>pairs</small></th><th scope="col">Frames</th>
          <th scope="col" title="Stable X bit calls">Stable X</th>
          <th scope="col" title="Supported X and Y bit positions per clock. Older reports cover bits 63–37.">Motion<small>X / Y</small></th>
          <th scope="col" title="Confirmed spacecraft number">ID</th></tr></thead>
        <tbody>{page.items.map(row => <tr key={row.id} className={row.id === id ? "minute-selected" : ""}>
          <th scope="row"><button type="button" onClick={() => select(row.id)} aria-current={row.id === id ? "true" : undefined}
            title={`${date(row.scheduled_utc_ns)} · ${row.id}`}>
            {time(row.scheduled_utc_ns)}{row.window_index ? ` · ${row.window_index}/3` : ""}</button>
            <small data-status={row.status} title={row.quality?.diagnosis}>{historyResult(row)}</small>
            {row.profile ? <small>{row.profile.algorithm_name} · {fullDuration(row.profile)}</small>
              : row.fullsamp && <small>{row.fullsamp.algorithm_name}</small>}</th>
          <td>{row.channel ?? row.planned_channel ?? "—"}
            {xyzTuning(row.tuning ?? row.planned_tuning) && <small>{xyzTuning(row.tuning ?? row.planned_tuning)}
              {row.rf_bandwidth_hz != null && ` · ${row.rf_bandwidth_hz / 1e6} MHz`}</small>}
            {row.channel == null && row.planned_channel != null && <small>Planned</small>}</td>
          <td>{gainLabel(row.gain_mode, row.manual_gain_db) ?? gainLabel(row.planned_gain_mode, row.planned_manual_gain_db) ?? "—"}
            {!row.gain_mode && row.planned_gain_mode && <small>Planned</small>}</td>
          <td>{decibels(row.quality?.rf_dbfs)}</td><td>{decibels(row.quality?.preamble_sinr_db)}</td><td>{row.quality?.seed_pairs ?? "—"}</td>
          <td>{row.accepted_frames ?? "—"}</td><td>{row.status === "no_clock" ? "—" : row.stable_x_bits ?? "—"}</td>
          <td title={row.fullsamp && `${row.fullsamp.algorithm_name} supported X and Y bit counts`}>{row.fullsamp ? (row.fullsamp.clocks.length ? row.fullsamp.clocks.map(c =>
            <div key={c.clock}>{row.fullsamp!.clocks.length > 1 && `C${c.clock} · `}
              {c.motion.axes.X?.supported_bits ?? "—"} / {c.motion.axes.Y?.supported_bits ?? "—"}</div>) : "—")
            : <>{(row.velocity_prior ?? row.xy_motion)?.supported_by_clock?.map(c =>
            <div key={c.clock} title={`Clock ${c.clock} · ${c.x} supported X positions, ${c.y} supported Y positions`}>
              {(row.clock_count ?? 0) > 1 && `C${c.clock} · `}{c.x} / {c.y}
              {!row.velocity_prior && <small>Upper 27</small>}
            </div>)}{!(row.velocity_prior ?? row.xy_motion)?.supported_by_clock?.length && "—"}</>}</td>
          <td>{(row.fullsamp ? row.fullsamp.confirmed_ids : row.confirmed_ids)?.join(", ") || "—"}
            {row.profile && [...new Set([...(row.profile.views.first_half?.confirmed_ids ?? []), ...(row.profile.views.second_half?.confirmed_ids ?? [])])]
              .filter(n => !row.profile!.views.full.confirmed_ids.includes(n)).map(n => <small key={n}>{n} · half only</small>)}</td></tr>)}</tbody></table></div>
          <p className="minute-table-key">— No value available</p></>
        : <p>No scheduled capture attempts on this page.</p>}
        <nav aria-label="Capture history pages">
          {page.items.length > 0 && <a download href={base + "/los-trends.csv?" +
            new URLSearchParams(page.items.map(row => ["burst", row.id])).toString()}>
            LOS metrics for this page (CSV)</a>}
          {cursor && <button onClick={() => { setCursors(c => c.slice(0,-1)); select(""); }}>Newer</button>}
          {page.next_before && <button onClick={() => { setCursors(c => [...c, page.next_before!]); select(""); }}>Older</button>}
          {(chosen || cursor) && <button onClick={() => { setCursors([]); select(""); }}>Follow latest</button>}
        </nav></> : !listError && <p>Loading capture history…</p>}
    </section><section className="minute-detail" aria-label="Selected minute burst">
      {detailError && <p role="alert">{detailError}</p>}
      {detail ? <><h2>{date(detail.scheduled_utc_ns)} · {time(detail.scheduled_utc_ns)}</h2>
        <p className="minute-zone">{localZone} · <code>{detail.id}</code></p>
        {detail.channel != null ? <p>Verified channel {detail.channel}
          {detail.planned_channel != null && detail.planned_channel !== detail.channel && ` · planned channel ${detail.planned_channel}`}</p>
          : detail.planned_channel != null && <p>Planned channel {detail.planned_channel}</p>}
        {tuning && <p>{verifiedTuning ? "Verified tuning" : "Planned tuning"} · {tuning}
          {frequency != null && ` · ${(frequency / 1e6).toFixed(6)} MHz IF`}
          {bandwidth != null && ` · ${bandwidth / 1e6} MHz RF bandwidth`}</p>}
        {detail.tuning === "xyz_direct_49_68" && <p>The guarded bit map uses nominal RF filter edges. The usable passband for this setting has yet to be measured.</p>}
        {(actualGain || plannedGain) && <p>{actualGain ? `Verified gain · ${actualGain}` : `Planned gain · ${plannedGain}`}
          {actualGain && plannedGain && actualGain !== plannedGain && ` · planned ${plannedGain}`}
          {detail.gain_mode === "slow_attack" && detail.capture_state?.gain_before_db != null
            && detail.capture_state?.gain_after_db != null && ` · RFIC readback ${detail.capture_state.gain_before_db} dB before capture, ${detail.capture_state.gain_after_db} dB after capture`}</p>}
        {detail.window_index && <p>Burst {detail.window_index} of 3{detail.capture_mode ? ` · ${detail.capture_mode}` : ""}
          {detail.previous_gap_samples != null && detail.recording
            ? ` · ${(1000 * detail.previous_gap_samples / detail.recording.sample_rate_hz).toFixed(3)} ms gap from prior burst`
            : detail.previous_gap_host_bracket_ns?.length === 2
              ? ` · host gap bracket ${detail.previous_gap_host_bracket_ns.map(n => (n/1e6).toFixed(1)).join("–")} ms` : ""}</p>}
        {attempts != null && <p>{attempts} capture {attempts === 1 ? "attempt" : "attempts"}
          {dropped != null && ` · ${dropped} dropped for receiver overflow`}</p>}
        {(!detail.quality?.diagnosis || !report) && <p><strong>{states[detail.status] ?? detail.status}</strong>{detail.message ? ` · ${detail.message}` : ""}</p>}
        {report && <>
          {detail.profile?.algorithm_name === "FULLSAMP07" && detail.profile.trajectory_analysis && <section className="minute-motion">
            <h3>FULLSAMP07 · Joint XYZ trajectories</h3>
            <p>{detail.profile.trajectory_analysis.predicted_frames} of {detail.profile.trajectory_analysis.native_frames} native frame observations
              received a trajectory prediction. The symmetric fallback supplied {detail.profile.trajectory_analysis.source_frames?.prefix ?? 0} directly.</p>
            <p><a href={prefix+"/artifacts/full--fullsamp07-selection.png"}>Trajectory sources and held XYZ agreement by bit</a>
              {" · "}<a href={prefix+"/artifacts/full--fullsamp07.json"}>Per-fold trajectories, velocities and RF evidence</a></p>
          </section>}
          {detail.profile?.algorithm_name === "FULLSAMP06" && <MinuteFallback key={detail.id}
            recording={detail.id} artifactBase={prefix+"/artifacts"}/>}
          {detail.los_metrics && <MinuteLosMotion metrics={detail.los_metrics} artifactBase={prefix+"/artifacts"}/>}
          {["FULLSAMP06", "FULLSAMP07"].includes(detail.profile?.algorithm_name ?? "") && <h3>FULLSAMP05 bit estimates and ground tracks</h3>}
          <MinuteBitSupport burst={detail.id} primary={detail.fullsamp ?? report.fullsamp} profile={detail.profile} zMasks={detail.z_bit_masks}/>
          {detail.ground_tracks && <MinuteGroundTracks tracks={detail.ground_tracks} artifactBase={`${prefix}/artifacts`}/>}
          {detail.xyz_decision_audit && <MinuteDecisionAudit audit={detail.xyz_decision_audit}
            artifactBase={`${prefix}/artifacts`} artifacts={report.artifacts}/>}
          {detail.xyz_byte_offsets && <MinuteByteOffsets offsets={detail.xyz_byte_offsets}/>}
          {detail.profile && <MinuteProfile profile={detail.profile}/>}
          {report.fullsamp && <MinuteFullsamp result={report.fullsamp}/>}
          {report.recovery && <MinuteRecovery recovery={report.recovery} actualIf={detail.recording?.actual_if_hz}
            artifactBase={`${prefix}/artifacts`} artifacts={report.artifacts}/>}
          {detail.donor_context && <MinuteDonorContext context={detail.donor_context}/>}
          {report.fullsamp ? report.velocity_prior && <details><summary>FULLSAMP01 comparison</summary>
            <MinuteVelocity summary={report.velocity_prior} clocks={report.clocks}/></details> : report.velocity_prior
            ? <MinuteVelocity summary={report.velocity_prior} clocks={report.clocks}/>
            : <MinuteMotion summary={report.xy_motion} clocks={report.clocks}/>}
          {currentPlot && <figure>
            {availableDiagnostics.length > 0 && <div className="minute-timing-plots" role="group" aria-label="Capture diagnostics">
              {availableDiagnostics.map(([name, label]) => <button key={name} type="button"
                aria-pressed={currentPlot.name === name} onClick={() => setPlot(name)}>{label}</button>)}
              {detail.profile?.views.full.status === "no_clock" &&
                <p>The full window yielded no frame clock for a carrier or frame-stretch fit.</p>}
            </div>}
            {images.length > 1 && <label>Plot <select value={currentPlot.name} onChange={e => setPlot(e.target.value)}>
            {images.map(a => <option key={a.name} value={a.name}>{a.label}</option>)}</select></label>}
            <a href={`${prefix}/artifacts/${encodeURIComponent(currentPlot.name)}`}><img src={`${prefix}/artifacts/${encodeURIComponent(currentPlot.name)}`}
              alt={currentPlot.label} /></a></figure>}</>}
        {detail.profile ? null : (report || detail.quality?.stages?.length) ? <MinuteQuality quality={detail.quality} result={detail} noClock={detail.status === "no_clock"}/>
          : (detail.status === "skipped" || detail.status === "failed") && <p>Acquisition ended before a window verified. RF power, timing, and payload measurements are unavailable.</p>}
        {report && <>
          {report.velocity_prior && report.xy_motion && <details><summary>Upper-27 motion comparison</summary>
            <MinuteMotion summary={report.xy_motion} clocks={report.clocks}/>
          </details>}
          {report.clocks.map(c => <p key={c.clock}><b>Clock {c.clock}</b> · {c.accepted_frames} synchronized · {c.eligible_frames} eligible
            {c.stable_bits.length ? ` · Stable X bits ${c.stable_bits.map(b => `X${b.bit}=${b.value}`).join(", ")}` : ""}</p>)}
          <details><summary>Analysis files</summary><ul>{report.artifacts.map(a =>
            <li key={a.name}><a href={`${prefix}/artifacts/${encodeURIComponent(a.name)}`}>{a.label}</a> ({a.kind.toUpperCase()})</li>)}</ul></details></>}
        {detail.recording && <details><summary>Verified IQ and capture metadata</summary>
          <p>{detail.recording.samples_per_rx.toLocaleString()} complex samples · {(detail.recording.iq_bytes/1e6).toFixed(1)} MB science IQ
            · {(detail.recording.actual_if_hz/1e6).toFixed(6)} MHz IF</p>
          <p><a href={prefix + "/raw/capture.json"}>Capture manifest</a> · <a href={prefix + "/raw/verified.json"}>Verification receipt</a></p>
          <div className="minute-raw-files">{detail.recording.science_files.map((n,i) => <a key={n} href={prefix + "/raw/" + encodeURIComponent(n)} download={n}>IQ {i+1}</a>)}
            <a href={prefix + "/raw/" + encodeURIComponent(detail.recording.witness_file)} download={detail.recording.witness_file}>Counter witness</a></div></details>}
      </> : id && !detailError && <p>Loading selected burst…</p>}
    </section></div>
  </main>;
}
