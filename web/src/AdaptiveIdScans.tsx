import { useEffect, useState } from "react";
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
}
interface History { items: Scan[]; next_before: string | null }
interface Channel extends Totals { channel: number; by_id: { id: number; visits: number; measured_frames: number }[] }
interface Frame {epoch: number; offset_ms: number; sample_counter: string}
interface Visit {
  pair_index: number; channel: number; edge_at: string | null; id_at: string | null; edge_state: "matched" | "quiet" | "unusable";
  id_state: string; id: number | null; measured_frames: number; clock_epochs: number; frames?: Frame[];
  gap_ms: number | null; edge_if_hz: number | null; id_if_hz: number | null; status: string;
  id_reason?: string | null; edge_reason?: string | null;
}
interface Report extends Scan { channels: Channel[]; visits: Visit[]; artifacts: string[]; error?: string | null }
const captions: Record<string, string> = {
  "timeline.png": "Edge and ID observations by channel and time",
  "yield.png": "ID decode yield after matched and quiet edges",
};
const states: Record<string, string> = {
  id_confirmed_active: "Confirmed ID", sync_only: "Frame lock only", unknown: "No confirmed lock",
  invalid: "Invalid IQ", error: "Decoder error", unavailable: "Unavailable",
};
function yieldText({decoded, eligible}: Yield) {
  return eligible ? `${decoded}/${eligible} (${(100 * decoded / eligible).toLocaleString(undefined, {maximumFractionDigits: 1})}%)` : "No eligible visits";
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
function ScanDetail({report}: {report: Report}) {
  const totals = report.totals;
  return <article aria-labelledby="adaptive-id-detail">
    <h2 id="adaptive-id-detail"><time dateTime={report.started_at}>{stamp(report.started_at, true)}</time></h2>
    <p>Channels {report.bank} · {report.edge} edge · {report.selection_mode} · {report.status} · {report.sample_rate_hz / 1e6} MS/s · {report.rf_bandwidth_hz / 1e6} MHz RF bandwidth · {report.gain_db} dB gain · {report.edge_ms} ms edge / {report.id_ms} ms ID</p>
    {report.error && <p role="alert">{report.error}</p>}
    <dl className="aid-metrics">
      <div><dt>Complete pairs</dt><dd>{totals.complete_pairs} / {totals.pairs}</dd></div>
      <div><dt>Decoded ID dwells</dt><dd>{totals.decoded_visits}</dd></div>
      <div><dt>Measured frame starts</dt><dd>{totals.measured_frames}</dd></div>
      <div><dt>Recovered low-15 IDs</dt><dd>{totals.ids.join(", ") || "None"}</dd></div>
    </dl>
    <ChannelTable report={report}/>
    {report.artifacts.length > 0 && <section className="aid-figures" aria-label="Scan diagnostics">
      {report.artifacts.filter(name => Object.hasOwn(captions, name)).map(name => {
        const src = `${root}/${encodeURIComponent(report.run_id)}/artifacts/${name}`;
        return <figure key={name}><a href={src} target="_blank" rel="noreferrer">
          <img src={src} loading="lazy" alt={captions[name]}/></a><figcaption>{captions[name]}</figcaption></figure>;
      })}
    </section>}
    <section aria-labelledby="adaptive-id-visits"><h3 id="adaptive-id-visits">Visits and measured frames</h3>
      <p>Times are local ({Intl.DateTimeFormat().resolvedOptions().timeZone}). Edge and ID dwells are sequential. Each ID is pooled across its dwell. Clock slots include inferred frame starts.</p>
      <div className="aid-scroll"><table aria-label="Captured edge and ID visits">
        <thead><tr><th>Pair</th><th>Channel</th><th>Edge arm</th><th>Edge pilot</th><th>Gap (ms)</th>
          <th>ID arm</th><th>ID result</th><th>Frame starts</th><th>Clock slots</th></tr></thead>
        <tbody>{report.visits.map(v => <tr key={v.pair_index}><th scope="row">{v.pair_index + 1}</th>
          <td>{v.channel}</td><td>{stamp(v.edge_at)}{v.edge_if_hz != null && <small>{(v.edge_if_hz / 1e6).toFixed(4)} MHz IF</small>}</td>
          <td>{v.edge_state}{v.edge_reason && <small>{v.edge_reason}</small>}</td><td>{v.gap_ms?.toFixed(1) ?? "—"}</td>
          <td>{stamp(v.id_at)}{v.id_if_hz != null && <small>{(v.id_if_hz / 1e6).toFixed(4)} MHz IF</small>}</td>
          <td>{v.id == null ? states[v.id_state] ?? v.id_state : `ID ${v.id}`}{v.id_reason && <small>{v.id_reason}</small>}{v.status !== "complete" && <small>{v.status}</small>}</td>
          <td><MeasuredFrames visit={v}/></td><td>{v.clock_epochs}</td></tr>)}</tbody>
      </table></div>
    </section>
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
          {stamp(it.started_at, true)} · {it.totals.ids.length ? `IDs ${it.totals.ids.join(", ")}` : "No confirmed ID"} · {it.totals.measured_frames} frame starts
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
