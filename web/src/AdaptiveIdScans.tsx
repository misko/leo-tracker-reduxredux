import { useEffect, useState } from "react";
import { NativeAdaptiveId, type NativeEvidence } from "./NativeAdaptiveId";
import "./adaptive-id-scans.css";

const root = "/api/v1/adaptive-id-scans";
const pageSize = 25;
const dateFormat = new Intl.DateTimeFormat(undefined, {
  month: "short", day: "numeric", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit",
  hourCycle: "h23", timeZoneName: "short",
});
const clockFormat = new Intl.DateTimeFormat(undefined, {
  hour: "2-digit", minute: "2-digit", second: "2-digit", fractionalSecondDigits: 3, hourCycle: "h23",
});
const stamp = (value: string | null, full = false) => value
  ? (full ? dateFormat : clockFormat).format(new Date(value)) : "—";
const scanUrl = (id: string) => `?view=adaptive-id-scans&adaptive_id=${encodeURIComponent(id)}`;
const selectedFromUrl = () => new URLSearchParams(window.location.search).get("adaptive_id");

interface Yield { decoded: number; eligible: number }
interface Totals {
  pairs: number; complete_pairs: number; measured_frames: number; clock_epochs: number;
  decoded_visits: number; ids: number[]; matched: Yield; quiet: Yield; excluded_pairs: number;
}
interface Scan {
  run_id: string; started_at: string; status: string; bank: string; edge: string; selection_mode: string;
  sample_rate_hz: number; rf_bandwidth_hz: number; edge_ms: number; id_ms: number; gain_db: number; totals: Totals;
  algorithm?: string; receiver_ids?: number[];
  native_summary?: {repeated_candidate_count: number; heldout_candidate_count: number};
}
interface History { items: Scan[]; next_before: string | null }
interface Channel extends Totals { channel: number; by_id: { id: number; visits: number; measured_frames: number }[] }
interface Frame {epoch: number; offset_ms: number; sample_counter: string}
interface SignCounts {
  id_agree: number; id_total: number; marker_agree: number; marker_total: number;
  measured_id_agree?: number; measured_id_total?: number; pooled_id_agree?: number; pooled_id_total?: number;
}
interface PhaseComparison { same_frame: SignCounts; shared_dwell: SignCounts }
interface PhaseSummary extends PhaseComparison {
  scored_visits: number; measured_frames: number; fitted_slots: number;
  coherent_candidate_visits: number; coherent_candidate_ids_low15: number[];
}
interface BitReadout {
  agree: number; total: number; ones: number; measured_agree: number; measured_total: number; folds_agree: number; folds_total: number;
}
interface BitEvidence {bit: number; same_frame: BitReadout; shared_phase: BitReadout}
interface HeldFold {
  fold: number; training_slots: number; held_slots: number; train_word_low15: number | null;
  training_weight: number; held_weight: number;
}
interface WeightChecks {folds: HeldFold[]; supported_bits: number; supported_markers: number}
interface FrameHoldout {
  scheme: string; seed: number; control_count: number; qualified_controls: string[];
  weightings: {equal: WeightChecks; sync: WeightChecks};
}
interface VisitPhase extends Partial<PhaseComparison> {
  status: "scored" | "unavailable" | "error"; reason?: string | null; coherent_candidate_low15?: number | null;
  bits?: BitEvidence[]; frame_holdout?: FrameHoldout;
}
interface Visit {
  pair_index: number; channel: number; edge_at: string | null; id_at: string | null; edge_state: "matched" | "quiet" | "unusable";
  id_state: string; id: number | null; measured_frames: number; clock_epochs: number; frames?: Frame[];
  gap_ms: number | null; edge_if_hz: number | null; id_if_hz: number | null; status: string;
  id_reason?: string | null; edge_reason?: string | null;
  adaptid01?: VisitPhase; adaptid02?: VisitPhase;
  ids?: number[]; selected_receiver?: number | null; receivers?: Record<string, Visit>;
  edge_power_dbfs?: number | null; edge_quality_flags?: string[]; id_quality_flags?: string[];
}
interface Report extends Scan {
  native?: NativeEvidence | null;
  channels: Channel[]; visits: Visit[]; artifacts: string[]; error?: string | null;
  adaptid01?: PhaseSummary; adaptid02?: PhaseSummary; downloads?: string[];
  receiver_totals?: Record<string, Totals>; different_id_visits?: number;
}
const captions: Record<string, string> = {
  "edge-id-doppler.png": "Edge Doppler and ID-read CFO",
  "edge-doppler.png": "Native edge pilot Doppler by channel and receiver",
  "candidate-timing.png": "Measured ID frame starts and repeated low-15 words by channel and receiver",
  "cadence.png": "Window gaps and same-channel revisits from the radio sample counters",
  "adaptid03-doppler.png": "ADAPTID03 Doppler by channel and receiver · edge pilots and ID preambles",
  "timeline.png": "Edge and ID observations by channel and time",
  "yield.png": "ID decode yield after matched and quiet edges",
  "adaptid01-bits.png": "Held-out agreement by spacecraft ID bit",
  "adaptid01-phase.png": "ID-carrier phase by frame and phase estimate",
  "adaptid02-bits.png": "Random held-frame agreement by spacecraft ID bit",
  "adaptid02-phase.png": "ID-carrier phase by frame and phase estimate",
};
const nativeDownloads: Record<string, string> = {
  "edge-lanes.csv": "Edge measurements by receiver",
  "per-receiver-words.csv": "ID words and frame starts by receiver",
  "candidate-witnesses.csv": "Candidate witness pairs",
  "edge-id-yield.csv": "ID evidence after passing and quiet edges",
  "native-visits.csv": "Visit counters, tunings and quality",
};
const states: Record<string, string> = {
  id_confirmed_active: "Confirmed ID", sync_only: "Frame lock only", unknown: "No confirmed lock",
  invalid: "Invalid IQ", error: "Decoder error", unavailable: "Unavailable",
};
function yieldText({decoded, eligible}: Yield) {
  return eligible ? `${decoded}/${eligible} (${(100 * decoded / eligible).toLocaleString(undefined, {maximumFractionDigits: 1})}%)` : "No eligible visits";
}
function signs(agree: number, total: number) {
  return total ? `${(100 * agree / total).toFixed(1)}% (${agree.toLocaleString()} / ${total.toLocaleString()})` : "No scored signs";
}
function artifactUrl(runId: string, name: string) {
  return `${root}/${encodeURIComponent(runId)}/artifacts/${encodeURIComponent(name)}`;
}
function PhaseTable({comparison, label}: {comparison: PhaseComparison; label: string}) {
  const before = comparison.same_frame, after = comparison.shared_dwell;
  return <div className="aid-scroll"><table aria-label={label}>
    <thead><tr><th>Held-out observation</th><th>Same-frame phase</th><th>Shared dwell phase</th></tr></thead>
    <tbody>
      <tr><th scope="row">Known marker signs</th><td>{signs(before.marker_agree, before.marker_total)}</td><td>{signs(after.marker_agree, after.marker_total)}</td></tr>
      <tr><th scope="row">ID signs agreeing with the training word</th><td>{signs(before.id_agree, before.id_total)}</td><td>{signs(after.id_agree, after.id_total)}</td></tr>
      {before.measured_id_total != null && after.measured_id_total != null && before.measured_id_agree != null && after.measured_id_agree != null && <tr>
        <th scope="row">ID signs at measured starts only</th><td>{signs(before.measured_id_agree, before.measured_id_total)}</td>
        <td>{signs(after.measured_id_agree, after.measured_id_total)}</td></tr>}
      {before.pooled_id_total != null && after.pooled_id_total != null && before.pooled_id_agree != null && after.pooled_id_agree != null && <tr>
        <th scope="row">ID signs pooled within each held-out fold</th><td>{signs(before.pooled_id_agree, before.pooled_id_total)}</td>
        <td>{signs(after.pooled_id_agree, after.pooled_id_total)}</td></tr>}
    </tbody>
  </table></div>;
}
function PhaseDiagnostics({report}: {report: Report}) {
  const phase = report.adaptid02 ?? report.adaptid01;
  if (!phase) return null;
  const algorithm = report.adaptid02 ? "ADAPTID02" : "ADAPTID01";
  const download = algorithm.toLowerCase() + "-evidence.json.gz";
  return <section aria-labelledby="aid-phase-heading">
    <h3 id="aid-phase-heading">{algorithm} bit recovery</h3>
    <p>{phase.scored_visits} scored {phase.scored_visits === 1 ? "dwell" : "dwells"} · {phase.measured_frames.toLocaleString()} measured starts · {phase.fitted_slots.toLocaleString()} total clock slots{report.receiver_totals && " · one selected receiver per dwell"}</p>
    {report.adaptid02 && <p>Each frame is held out once in four random folds across its dwell. The ID reader fits the other three folds with equal and preamble weights, then checks the predicted bits and reserved markers on the held frames.</p>}
    {phase.scored_visits > 0 ? <>
      <p>Four reserved markers have known signs. ID agreement counts individual bit signs matching a word fitted on the other three random folds. Counts pool the scored visits.</p>
      <PhaseTable comparison={phase} label="Scan phase agreement"/>
      <p>Shared-phase candidate IDs (low 15 bits) · <strong>{phase.coherent_candidate_ids_low15.join(", ") || "None"}</strong>
        {phase.coherent_candidate_visits > 0 && ` in ${phase.coherent_candidate_visits} ${phase.coherent_candidate_visits === 1 ? "dwell" : "dwells"}`}.
        {" "}Complete ID acceptance uses the joint word and marker checks.</p>
    </> : <p>No dwell produced held-out phase measurements.</p>}
    {report.downloads?.includes(download) && <a
      href={artifactUrl(report.run_id, download)}>Download per-frame and per-bit evidence (JSON.gz)</a>}
  </section>;
}
function vote({ones,total}: BitReadout) {
  if (!total) return "No scored signs";
  const lead = 2 * ones - total;
  return `${ones} / ${total} · ${lead === 0 ? "tie" : lead > 0 ? "favors 1" : "favors 0"}`;
}
function BitVotes({bits, pair}: {bits: BitEvidence[]; pair: number}) {
  return <details><summary>Per-bit votes</summary>
    <p>Votes count frames whose carrier phase favors 1. Agreement compares the observed sign to the other random folds’ training word.</p>
    <div className="aid-scroll"><table aria-label={`Per-bit votes for pair ${pair}`}>
      <thead><tr><th>Bit</th><th>Same-frame votes for 1</th><th>Shared-phase votes for 1</th>
        <th>Shared-phase agreement</th><th>Measured-start agreement</th><th>Folds agreeing</th></tr></thead>
      <tbody>{[...bits].sort((a,b) => b.bit-a.bit).map(b => {
        const s = b.shared_phase;
        return <tr key={b.bit}><th scope="row">{b.bit === 14 ? "MSB 14" : b.bit === 0 ? "LSB 0" : b.bit}</th>
          <td>{vote(b.same_frame)}</td><td>{vote(s)}</td><td>{signs(s.agree,s.total)}</td>
          <td>{signs(s.measured_agree,s.measured_total)}</td><td>{s.folds_total ? `${s.folds_agree} / ${s.folds_total}` : "No scored folds"}</td></tr>;
      })}</tbody>
    </table></div>
  </details>;
}
function FoldChecks({holdout, pair}: {holdout: FrameHoldout; pair: number}) {
  const {equal,sync} = holdout.weightings;
  return <details><summary>Random frame holdout</summary>
    <div className="aid-scroll"><table aria-label={`Random frame holdout for pair ${pair}`}>
      <thead><tr><th>Random fold</th><th>Train / held frames</th><th>Equal-weight ID</th>
        <th>Preamble-weighted ID</th><th>Preamble weight sum (train / held)</th></tr></thead>
      <tbody>{equal.folds.map((f,i) => <tr key={f.fold}><th scope="row">{f.fold + 1}</th>
        <td>{f.training_slots} / {f.held_slots}</td><td>{f.train_word_low15 ?? "Undetermined"}</td>
        <td>{sync.folds[i].train_word_low15 ?? "Undetermined"}</td>
        <td>{sync.folds[i].training_weight.toPrecision(3)} / {sync.folds[i].held_weight.toPrecision(3)}</td>
      </tr>)}</tbody></table>
      <table aria-label={`Pooled held-frame checks for pair ${pair}`}>
        <thead><tr><th>Weighting</th><th>Supported ID bits</th><th>Reserved markers</th></tr></thead>
        <tbody>{([{label:"Equal",scores:equal},{label:"Preamble",scores:sync}]).map(({label,scores}) =>
          <tr key={label}><th scope="row">{label}</th><td>{scores.supported_bits} / 15</td>
            <td>{scores.supported_markers} / 4</td></tr>)}</tbody>
      </table></div>
    <p>Random seed {holdout.seed} · Passing controls {holdout.qualified_controls.length} / {holdout.control_count}
      {holdout.qualified_controls.length > 0 && ` (${holdout.qualified_controls.join(", ")})`}</p>
  </details>;
}
function VisitPhaseDetail({visit}: {visit: Visit}) {
  const phase = visit.adaptid02 ?? visit.adaptid01;
  if (!phase) return <>—</>;
  const folds = phase.frame_holdout && <FoldChecks holdout={phase.frame_holdout} pair={visit.pair_index+1}/>;
  if (phase.status !== "scored" || !phase.same_frame || !phase.shared_dwell) {
    return <>{phase.status === "error" ? "Phase analysis error" : "Unavailable"}{phase.reason && <small>{phase.reason}</small>}{folds}</>;
  }
  return <>{phase.coherent_candidate_low15 != null && <small>Shared-phase candidate {phase.coherent_candidate_low15}</small>}
    {folds}
    <details><summary>Phase agreement</summary>
    <PhaseTable comparison={{same_frame:phase.same_frame, shared_dwell:phase.shared_dwell}}
      label={`Phase agreement for pair ${visit.pair_index + 1}`}/>
    {!!phase.bits?.length && <BitVotes bits={phase.bits} pair={visit.pair_index + 1}/>}
  </details></>;
}
async function get<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, {signal, cache: "no-store"});
  if (!response.ok) throw new Error(`Could not load adaptiveID scans (HTTP ${response.status}).`);
  return response.json();
}

function ChannelTable({report}: {report: Report}) {
  return <section aria-labelledby="adaptive-id-channels">
    <h3 id="adaptive-id-channels">ID recovery by channel</h3>
    <p>Each rate counts decoded IDs per eligible edge–ID pair. Excluded pairs ({report.totals.excluded_pairs}).</p>
    <div className="aid-scroll"><table aria-label="ID recovery by channel">
      <thead><tr><th>Channel</th><th>Complete / attempted pairs</th><th>Low-15 ID · decoded visits</th><th>After a matched edge</th>
        <th>After a quiet edge</th><th>Measured frame starts</th><th>Clock slots</th></tr></thead>
      <tbody>{report.channels.map(ch => <tr key={ch.channel}><th scope="row">{ch.channel}</th><td>{ch.complete_pairs} / {ch.pairs}</td>
        <td>{ch.by_id.length ? ch.by_id.map(id => <span className="aid-id" key={id.id}
          title={`${id.measured_frames} frame starts in these ID dwells`}>{id.id} × {id.visits}</span>) : "None"}</td>
        <td>{yieldText(ch.matched)}</td><td>{yieldText(ch.quiet)}</td><td>{ch.measured_frames}</td><td>{ch.clock_epochs}</td>
      </tr>)}</tbody>
    </table></div>
  </section>;
}
function MeasuredFrames({visit}: {visit: Visit}) {
  if (!visit.frames?.length) return <>{visit.measured_frames}</>;
  return <details><summary>{visit.measured_frames} measured</summary>
    <table aria-label={`Measured frame starts for pair ${visit.pair_index + 1}`}>
      <thead><tr><th>Clock slot</th><th>Offset in ID IQ (ms)</th><th>Sample counter</th></tr></thead>
      <tbody>{visit.frames.map(f => <tr key={f.epoch}><td>{f.epoch}</td><td>{f.offset_ms.toFixed(3)}</td><td>{f.sample_counter}</td></tr>)}</tbody>
    </table></details>;
}
function ReceiverTotals({report}: {report: Report}) {
  if (!report.receiver_totals) return null;
  return <section aria-labelledby="aid-receivers"><h3 id="aid-receivers">Receiver results</h3>
    <p>Both receivers sampled each dwell simultaneously. The scan counts each visit once and takes frame counts from its selected receiver.
      {" "}{report.different_id_visits ?? 0} visits had different accepted IDs on the two receivers.</p>
    <div className="aid-scroll"><table aria-label="ID recovery by receiver">
      <thead><tr><th>Receiver</th><th>Decoded visits</th><th>Low-15 IDs</th><th>After matched edge</th><th>After quiet edge</th><th>Measured starts</th></tr></thead>
      <tbody>{Object.entries(report.receiver_totals).map(([rx,r]) => <tr key={rx}><th scope="row">RX{rx} · physical RX{Number(rx)+1}</th>
        <td>{r.decoded_visits} / {r.pairs}</td><td>{r.ids.join(", ") || "None"}</td><td>{yieldText(r.matched)}</td>
        <td>{yieldText(r.quiet)}</td><td>{r.measured_frames}</td></tr>)}</tbody>
    </table></div>
  </section>;
}
function ReceiverVisits({visit}: {visit: Visit}) {
  if (!visit.receivers) return <VisitPhaseDetail visit={visit}/>;
  return <>{Object.entries(visit.receivers).map(([rx,lane]) => <details key={rx}>
    <summary>RX{rx} · {lane.id == null ? states[lane.id_state] ?? lane.id_state : `ID ${lane.id}`}</summary>
    <p>Edge {lane.edge_state}{lane.edge_power_dbfs != null && ` · ${lane.edge_power_dbfs.toFixed(1)} dBFS`}
      {lane.edge_quality_flags?.length ? ` · ${lane.edge_quality_flags.join(", ")}` : ""}
      {lane.edge_reason && !lane.edge_quality_flags?.length && ` · ${lane.edge_reason}`}</p>
    <p>ID quality flags · {lane.id_quality_flags?.join(", ") || (lane.id_at ? "None" : "No recording")}
      {lane.id_reason && ` · ${lane.id_reason}`}</p>
    <p>Clock slots · {lane.clock_epochs}</p><MeasuredFrames visit={lane}/><VisitPhaseDetail visit={lane}/>
  </details>)}</>;
}
function ScanDetail({report}: {report: Report}) {
  const totals = report.totals;
  const isNative = report.algorithm === "ADAPTID04";
  return <article aria-labelledby="adaptive-id-detail">
    <h2 id="adaptive-id-detail"><time dateTime={report.started_at}>{stamp(report.started_at, true)}</time></h2>
    <p>Channels {report.bank} · {report.edge} edge · {report.selection_mode} · {report.status} · {report.receiver_ids?.length === 2 ? "2R · RX0 + RX1" : "1R · RX0"} · {report.sample_rate_hz / 1e6} MS/s per receiver · {report.rf_bandwidth_hz / 1e6} MHz RF bandwidth · {report.gain_db} dB gain · {report.edge_ms} ms edge / {report.id_ms} ms ID</p>
    {report.error && <p role="alert">{report.error}</p>}
    {isNative && report.native && <NativeAdaptiveId evidence={report.native}/>}
    {!isNative && <><dl className="aid-metrics">
      <div><dt>Complete pairs</dt><dd>{totals.complete_pairs} / {totals.pairs}</dd></div>
      <div><dt>Decoded ID dwells</dt><dd>{totals.decoded_visits}</dd></div>
      <div><dt>Measured frame starts</dt><dd>{totals.measured_frames}</dd></div>
      <div><dt>Recovered low-15 IDs</dt><dd>{totals.ids.join(", ") || "None"}</dd></div>
    </dl>
    <ChannelTable report={report}/>
    <ReceiverTotals report={report}/>
    <PhaseDiagnostics report={report}/></>}
    {report.artifacts.length > 0 && <section className="aid-figures" aria-label="Scan diagnostics">
      {report.artifacts.filter(name => Object.hasOwn(captions, name)).map(name => {
        const src = artifactUrl(report.run_id, name);
        return <figure key={name}><a href={src} target="_blank" rel="noreferrer">
          <img src={src} loading="lazy" alt={captions[name]}/></a><figcaption>{captions[name]}</figcaption></figure>;
      })}
    </section>}
    {isNative && !!report.downloads?.length && <section><h3>Scan measurements</h3><ul>
      {report.downloads.filter(name => Object.hasOwn(nativeDownloads, name)).map(name => <li key={name}>
        <a href={artifactUrl(report.run_id, name)} download>{nativeDownloads[name]} (CSV)</a></li>)}
    </ul></section>}
    {!isNative && <section aria-labelledby="adaptive-id-visits"><h3 id="adaptive-id-visits">Visits and measured frames</h3>
      <p>Times are local ({Intl.DateTimeFormat().resolvedOptions().timeZone}). Edge and ID dwells are sequential. Each ID is pooled across its dwell. Clock slots include inferred frame starts.</p>
      <div className="aid-scroll"><table aria-label="Captured edge and ID visits">
        <thead><tr><th>Pair</th><th>Channel</th><th>Edge arm</th><th>Edge pilot</th><th>Gap (ms)</th>
          <th>ID arm</th><th>ID result</th><th>Frame starts</th><th>Clock slots</th>{(report.adaptid01 || report.adaptid02) && <th>Bit evidence</th>}</tr></thead>
        <tbody>{report.visits.map(v => <tr key={v.pair_index}><th scope="row">{v.pair_index + 1}</th>
          <td>{v.channel}</td><td>{stamp(v.edge_at)}{v.edge_if_hz != null && <small>{(v.edge_if_hz / 1e6).toFixed(4)} MHz IF</small>}</td>
          <td>{v.edge_state}{v.edge_reason && <small>{v.edge_reason}</small>}</td><td>{v.gap_ms?.toFixed(1) ?? "—"}</td>
          <td>{stamp(v.id_at)}{v.id_if_hz != null && <small>{(v.id_if_hz / 1e6).toFixed(4)} MHz IF</small>}</td>
          <td>{v.ids && v.ids.length > 1 ? `Different receiver IDs · ${v.ids.join(", ")}` : v.id == null ? states[v.id_state] ?? v.id_state : `ID ${v.id}`}{v.id_reason && <small>{v.id_reason}</small>}{v.status !== "complete" && <small>{v.status}</small>}</td>
          <td><MeasuredFrames visit={v}/>{v.selected_receiver != null && <small>RX{v.selected_receiver}</small>}</td><td>{v.clock_epochs}</td>{(report.adaptid01 || report.adaptid02) && <td><ReceiverVisits visit={v}/></td>}</tr>)}</tbody>
      </table></div>
    </section>}
  </article>;
}

export function AdaptiveIdScans() {
  const [selection, setSelection] = useState(selectedFromUrl);
  const [cursors, setCursors] = useState<string[]>([]);
  const cursor = cursors.at(-1);
  const [history, setHistory] = useState<History | null>(null);
  const [historyError, setHistoryError] = useState("");
  const [detail, setDetail] = useState<Report | null>(null);
  const [detailError, setDetailError] = useState("");
  const activeId = selection ?? history?.items[0]?.run_id;
  useEffect(() => {
    const restore = () => setSelection(selectedFromUrl());
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, []);
  useEffect(() => {
    const abort = new AbortController();
    let timer: number;
    setHistory(null); setHistoryError("");
    async function load() {
      try {
        const query = new URLSearchParams({limit: String(pageSize)});
        if (cursor) query.set("before", cursor);
        const data = await get<History>(`${root}?${query}`, abort.signal);
        if (!abort.signal.aborted) {setHistory(data); setHistoryError("");}
      } catch (e) {
        if (!abort.signal.aborted) setHistoryError(String(e));
      } finally {
        if (!abort.signal.aborted) timer = window.setTimeout(load, 15000);
      }
    }
    void load();
    return () => {abort.abort(); window.clearTimeout(timer);};
  }, [cursor]);
  useEffect(() => {
    setDetail(null); setDetailError("");
    if (!activeId) return;
    const abort = new AbortController();
    get<Report>(`${root}/${encodeURIComponent(activeId)}`, abort.signal)
      .then(report => {if (!abort.signal.aborted) setDetail(report);})
      .catch(e => {if (!abort.signal.aborted) setDetailError(String(e));});
    return () => abort.abort();
  }, [activeId]);
  function pick(id: string | null) {
    const url = new URL(window.location.href);
    url.searchParams.set("view", "adaptive-id-scans");
    if (id) url.searchParams.set("adaptive_id", id);
    else url.searchParams.delete("adaptive_id");
    if (url.href !== window.location.href) window.history.pushState(null, "", url);
    setSelection(id);
  }
  return <main className="adaptive-id-page">
    <header><h1>AdaptiveID scans</h1></header>
    {historyError && <p role="alert">{historyError}</p>}
    {!history && !historyError && <p role="status">Loading scan history…</p>}
    {history && !history.items.length && <p>No adaptiveID scans published on this page.</p>}
    {history && history.items.length > 0 && <nav aria-label="AdaptiveID scan history">
      <label>Scan <select value={selection ?? ""} onChange={e => pick(e.target.value || null)}>
        <option value="">Follow {cursor ? "newest on this page" : "latest scan"}</option>
        {selection && !history.items.some(it => it.run_id === selection) && <option value={selection}>{selection}</option>}
        {history.items.map(it => <option key={it.run_id} value={it.run_id}>
          {stamp(it.started_at, true)} · {it.status === "failed" ? "Failed" : it.native_summary
            ? `${it.native_summary.heldout_candidate_count} held-out low-15 · ${it.native_summary.repeated_candidate_count} repeated`
            : it.totals.ids.length ? `IDs ${it.totals.ids.join(", ")}` : "No confirmed ID"} · {it.totals.measured_frames} frame starts{it.algorithm && ` · ${it.algorithm}`}
        </option>)}
      </select></label>
      {activeId && <a href={scanUrl(activeId)}>Link to scan</a>}
    </nav>}
    {history && (cursors.length > 0 || history.next_before) && <nav aria-label="Scan history pages">
      <button disabled={!cursors.length} onClick={() => {pick(null); setCursors(c => c.slice(0, -1));}}>Newer</button>
      <button disabled={!history.next_before} onClick={() => {if (history.next_before) {pick(null); setCursors([...cursors, history.next_before]);}}}>Older</button>
    </nav>}
    {detailError && <p role="alert">{detailError}</p>}
    {activeId && !detailError && detail?.run_id !== activeId && <p role="status">Loading scan details…</p>}
    {detail && detail.run_id === activeId && <ScanDetail report={detail}/>}
  </main>;
}
