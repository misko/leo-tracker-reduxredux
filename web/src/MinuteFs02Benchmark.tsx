const root = "/reports/fullsamp-fs02";
const manifest = "5a96aaec1888e4976416f30e13aa4e2655468584b043fabed1ce0d719fb0f846";
const figures = [
  ["method-distributions.png", "Change in X and Y bit counts across fitted clocks"],
  ["gains-by-frame-count.png", "Combined X and Y gains by usable frame count"],
  ["bit-support-by-method.png", "X and Y bit positions supported by each method"],
] as const;

export function MinuteFs02Benchmark() {
  return <details className="minute-fs02">
    <summary>FS02 benchmark · 566 rooftop recordings</summary>
    <p>The frozen 400 ms cohort contains 229 acquired clocks and 220 motion fits.
      The figures compare each method with FULLSAMP02 on matched random held frames.</p>
    <p><a href={root+"/manifest.json"}>Dataset manifest</a> · SHA-256 <code>{manifest}</code></p>
    {figures.map(([name,title]) => <figure key={name}>
      <figcaption>{title} · <a href={root+"/"+name} download={name} aria-label={"Download "+title}>Download PNG</a></figcaption>
      <a href={root+"/"+name} aria-label={"Open "+title}>
        <img loading="lazy" src={root+"/"+name} alt={title}/>
      </a>
    </figure>)}
  </details>;
}
