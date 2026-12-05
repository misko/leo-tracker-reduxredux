type ClockTrack = {
  clock: number;
  status: "id_confirmed" | "position_candidate" | "unavailable";
  reason?: string;
  data: string;
  name?: string;
  norad?: number;
  global_png?: string;
  local_png?: string;
  midpoint_bounds_ms?: number;
  tle_agreement?: {radius_m: number; peer_n: number; p50_m: number};
  positions?: {utc_ns:number; latitude_deg:number; longitude_deg:number; altitude_m:number}[];
  rf_status?: "conditional_xy" | "unavailable";
  rf_observed_span_s?: readonly [number,number];
  elevation?: {verified_height:boolean; height_m:number; station_revision:string; tle_deg:number[]; rf_conditional_deg?:number[]};
  elevation_reason?: string;
  rf_axes?: {elapsed_s:number[]; source:string; frame:string; axes: Partial<Record<"X"|"Y",{values_m:number[]}>>};
  tle?: {
    provider: string; line1: string; line2: string; element_epoch_utc_ns: number;
    collected_utc_ns: number; catalog_sha256: string;
  };
};

export type GroundTracks = {status: "analyzed" | "no_clock" | "unavailable"; clocks: ClockTrack[]};

const utc = (ns: number) => new Date(ns / 1e6).toISOString().replace("T", " ").replace("Z", " UTC");

function extrapolation(c: ClockTrack, epoch: number) {
  const span = c.rf_observed_span_s;
  return span && (epoch < span[0] || epoch > span[1]) ? <small> (extrapolated)</small> : null;
}

export function MinuteGroundTracks({tracks, artifactBase}: {tracks: GroundTracks; artifactBase: string}) {
  const href = (name: string) => `${artifactBase}/${encodeURIComponent(name)}`;
  return <section className="minute-motion minute-ground-tracks" aria-label="Satellite ground tracks">
    <h3>Satellite ground tracks</h3>
    {tracks.status === "unavailable" && <p>The ground-track publication could not be verified.</p>}
    {tracks.status === "no_clock" && <p>No frame clock was acquired for an orbital comparison.</p>}
    {tracks.clocks.map(c => <article key={c.clock} aria-label={`Clock ${c.clock} ground track`}>
      <h4>Clock {c.clock}{c.name && ` · ${c.name}`}{c.norad != null && ` · NORAD ${c.norad}`}</h4>
      {c.status === "unavailable" ? <p>Map unavailable{c.reason && ` · ${c.reason.replaceAll("_", " ")}`}.</p> : <>
        <p><strong>{c.status === "id_confirmed" ? "Matched by spacecraft ID" : "Candidate matched by position"}</strong>
          {c.status === "position_candidate" && " · Identity is unconfirmed."}</p>
        <p>The curves show the satellite’s ground track from orbital elements available at capture time.
          {c.rf_status === "conditional_xy"
            ? " The RF overlay uses fitted X and Y together with the candidate orbit’s altitude and hemisphere to constrain Z. Its spread shows variation across random folds."
            : " A separate RF-derived position is unavailable."}
          {c.midpoint_bounds_ms != null && ` The capture midpoint has a ${c.midpoint_bounds_ms.toLocaleString(undefined, {maximumFractionDigits: 2})} ms timing bracket.`}</p>
        {c.rf_observed_span_s && <p>RF frames used for the fit span <strong>{c.rf_observed_span_s[0].toFixed(4)}–{c.rf_observed_span_s[1].toFixed(4)} s</strong> from the start of the recording.
          The one-second RF curve uses model extrapolation outside that span.</p>}
        {c.tle_agreement && <p><strong>Historical TLE agreement radius · {(c.tle_agreement.radius_m/1000).toFixed(3)} km.</strong>{" "}
          The shaded area uses the 95th percentile of ground-track differences between earlier and later elements for {c.tle_agreement.peer_n.toLocaleString()} comparable spacecraft,
          together with the timing bounds for the recording. It assumes this orbital association; absolute position accuracy is unknown.</p>}
        {c.positions && <table aria-label="TLE positions during the science interval">
          <caption>Predicted position during the one-second recording</caption>
          <thead><tr>{["Epoch", "Nominal UTC", "Latitude", "Longitude", "WGS84 altitude"].map(h => <th key={h}>{h}</th>)}</tr></thead>
          <tbody>{c.positions.map((p,i) => <tr key={p.utc_ns}><th>{["Start","Midpoint","End"][i]}</th>
            <td>{utc(p.utc_ns)}</td><td>{p.latitude_deg.toFixed(4)}°</td><td>{p.longitude_deg.toFixed(4)}°</td>
            <td>{(p.altitude_m/1000).toFixed(2)} km</td></tr>)}</tbody>
        </table>}
        {c.elevation && <>
          <table aria-label="Geometric elevation at station coordinates">
            <caption>Geometric elevation above the local horizon</caption>
            <thead><tr><th>Source</th>{["Start", "Midpoint", "End"].map(h => <th key={h}>{h}</th>)}</tr></thead>
            <tbody><tr><th>Causal TLE</th>{c.elevation.tle_deg.map((v, i) => <td key={i}>{v.toFixed(3)}°</td>)}</tr>
              {c.elevation.rf_conditional_deg && <tr><th>RF X/Y + TLE-constrained Z</th>
                {c.elevation.rf_conditional_deg.map((v, i) => <td key={i}>{v.toFixed(3)}°{extrapolation(c,i/2)}</td>)}</tr>}
            </tbody>
          </table>
          <p>{c.elevation.verified_height
            ? `Station height ${c.elevation.height_m} m above the WGS84 ellipsoid.`
            : "Roof height is unknown. These angles use a 0 m WGS84 ellipsoid reference at the station coordinates."}
            {" "}Station revision <code>{c.elevation.station_revision}</code>. Geometric elevation excludes atmospheric refraction.
            RF-only elevation is unavailable without an independently resolved Z coordinate.</p>
        </>}
        {c.elevation_reason && <p>Elevation unavailable · {c.elevation_reason}</p>}
        {([["Global", c.global_png], ["Local", c.local_png]] as const).map(([label, name]) => name &&
          <figure key={name}>
            <figcaption><a href={href(name)}>{label} ground track · full-resolution PNG</a></figcaption>
            <a href={href(name)} aria-label={`Open full-resolution ${label.toLowerCase()} map for clock ${c.clock}`}>
              <img src={href(name)} alt={`${label} ground track of ${c.name}, clock ${c.clock}`} loading="lazy"/>
            </a>
          </figure>)}
        {c.tle && <details open><summary>Causal two-line elements (TLE)</summary>
          <p>{c.tle.provider} · Elements epoch {utc(c.tle.element_epoch_utc_ns)} · Catalog collected {utc(c.tle.collected_utc_ns)}</p>
          <pre aria-label={`Two-line elements for clock ${c.clock}`}>{c.tle.line1}{"\n"}{c.tle.line2}</pre>
          <p><a href={`data:text/plain;charset=utf-8,${encodeURIComponent([c.name, c.tle.line1, c.tle.line2, ""].join("\n"))}`}
            download={`clock-${c.clock}-norad-${c.norad}.tle`}>Download these orbital elements (.tle)</a></p>
          <p>Catalog SHA-256 <code>{c.tle.catalog_sha256}</code></p>
        </details>}
      </>}
      {c.rf_axes && <>
        <table aria-label="RF-fitted rotating ECEF coordinates">
          <caption>RF-fitted coordinates in rotating ECEF (m)</caption>
          <thead><tr><th>Axis</th>{["Start", "Midpoint", "End"].map(h => <th key={h}>{h}</th>)}</tr></thead>
          <tbody>{(["X","Y"] as const).map(a => c.rf_axes?.axes[a] && <tr key={a}><th>{a}</th>
            {c.rf_axes.axes[a]!.values_m.map((v,i) => <td key={i}>{Math.round(v).toLocaleString()}{extrapolation(c,i/2)}</td>)}</tr>)}</tbody>
        </table>
        <p>These model estimates passed the held-frame RF checks using a fleet geometry prior.
          {c.status === "unavailable" && " RF-only elevation is unavailable without an independently resolved Z coordinate."}</p>
      </>}
      <p><a href={href(c.data)}>Clock {c.clock} ground-track data (JSON)</a></p>
    </article>)}
  </section>;
}
