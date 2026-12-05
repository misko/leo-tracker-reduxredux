import {useEffect, useState} from "react";

type Frame = {slot:number; held_fold:number; time_s:number; qualified_hex:string[]; matched_hex:string[]; matched_ones_hex:string[]};
type Clock = {clock:number; native_frames:number; original_frames:number; fallback_frames:number;
  unavailable_frames:number; fallback:Frame[]; qualified_counts:number[][][]; matched_counts:number[][][]};
type Evidence = {schema:string; recording:string; clocks:Clock[]};
const axes = ["X", "Y", "Z"];

function ranges(indices:number[]) {
  const labels:string[] = [];
  for (let i=0;i<indices.length;) {
    const lo=indices[i++];
    while (i<indices.length && indices[i]===indices[i-1]+1) i++;
    const hi=indices[i-1];
    labels.push(lo===hi ? String(lo) : lo+"–"+hi);
  }
  return labels.join(", ") || "None";
}

function indices(word:bigint) {
  return Array.from({length:64},(_,i)=>i).filter(i=>(word & (1n<<BigInt(i)))!==0n);
}

function ClockEvidence({clock:c}: {clock:Clock}) {
  const [index, select] = useState(0);
  const frame = c.fallback[index];
  return <section aria-label={`Trajectory evidence for clock ${c.clock}`}>
    <h4>Clock {c.clock}</h4>
    <p>{c.original_frames} original + <strong>{c.fallback_frames} fallback</strong> = {c.original_frames+c.fallback_frames} of {c.native_frames} native frames with a trajectory. {c.unavailable_frames} unavailable.</p>
    {c.fallback_frames>0 && <>
      <div className="minute-table-scroll"><table aria-label={`Added RF evidence for clock ${c.clock}`}>
        <thead><tr><th>Axis</th><th>Matching / qualified signs</th><th>Bit indices with a matching sign on an added frame</th></tr></thead>
        <tbody>{axes.map((a,j)=>{
          const matches=c.matched_counts[0][j], eligible=c.qualified_counts[0][j];
          return <tr key={a}><th scope="row">{a}</th><td>{matches.reduce((n,i)=>n+i,0).toLocaleString()} / {eligible.reduce((n,i)=>n+i,0).toLocaleString()}</td>
            <td>{ranges(matches.flatMap((n,i)=>n>0?[i]:[]))}</td></tr>;
        })}</tbody></table></div>
      <details><summary>Inspect an added frame</summary>
        <label>Frame slot <select value={index} onChange={e=>select(Number(e.target.value))}>
          {c.fallback.map((f,i)=><option key={f.slot} value={i}>{f.slot} · {(1000*f.time_s).toFixed(2)} ms · held fold {f.held_fold}</option>)}
        </select></label>
        <div className="minute-table-scroll"><table aria-label={`Held RF signs for frame ${frame.slot}`}>
          <thead><tr><th>Axis</th><th>Matching zero bits</th><th>Matching one bits</th><th>RF disagrees</th><th>RF unqualified</th></tr></thead>
          <tbody>{axes.map((a,j)=>{
            const matched=BigInt("0x"+frame.matched_hex[j]), qualified=BigInt("0x"+frame.qualified_hex[j]);
            const ones=BigInt("0x"+frame.matched_ones_hex[j]);
            return <tr key={a}><th scope="row">{a}</th><td>{ranges(indices(matched & ~ones))}</td><td>{ranges(indices(ones))}</td>
              <td>{ranges(indices(qualified & ~matched))}</td><td>{ranges(indices(~qualified))}</td></tr>;
          })}</tbody></table></div>
      </details>
    </>}
  </section>;
}

export function MinuteFallback({recording, artifactBase}: {recording:string; artifactBase:string}) {
  const [data,setData]=useState<Evidence|null>(null), [error,setError]=useState(false);
  const evidence=artifactBase+"/full--fullsamp06-fallback.json";
  const image=artifactBase+"/full--fullsamp06-fallback.png";
  useEffect(()=>{
    const controller=new AbortController();
    setData(null);setError(false);
    async function read() {
      const response=await fetch(evidence,{signal:controller.signal,cache:"no-store"});
      if (!response.ok) throw Error();
      const doc:Evidence=await response.json();
      if (doc.schema!=="leo.rooftop-fullsamp06-fallback-evidence/v1" || doc.recording!==recording || !Array.isArray(doc.clocks)) throw Error();
      if (!controller.signal.aborted) setData(doc);
    }
    read().catch(()=>{if (!controller.signal.aborted) setError(true);});
    return ()=>controller.abort();
  },[evidence,recording]);
  return <section className="minute-motion" aria-label="FULLSAMP06 trajectory coverage">
    <h3>FULLSAMP06 · Original and fallback trajectories</h3>
    {error ? <p role="status">Fallback evidence could not be loaded for this recording.</p> :
      data ? data.clocks.length ? <>
        <p>Fallback fills missing original trajectories. Each match counts one predicted bit that agrees with both qualified held RF readings on the same frame. A single match can occur by chance.</p>
        {data.clocks.map(c=><ClockEvidence clock={c} key={c.clock}/>)}
      </> : <p>No acquired frame clock.</p> : <p role="status">Loading trajectory evidence…</p>}
    <figure><a href={image}><img loading="lazy" src={image} alt="Trajectory source by native frame slot and held RF matches for each added X, Y and Z bit"/></a></figure>
    <p><a href={evidence}>Frame slots, bit masks and displaced controls (JSON)</a>{" · "}
      <a href={artifactBase+"/full--fullsamp06.json"}>Original and selected XYZ trajectories (JSON)</a></p>
  </section>;
}
