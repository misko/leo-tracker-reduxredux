import {useId, useRef, useState} from "react";
import type {FullsampSummary} from "./MinuteFullsamp";
import {profileWindows, xyzTuning, type Profile} from "./MinuteProfile";
import reference from "./rooftop200msBitReference.json";

type Field = "ID" | "X" | "Y" | "Z";
type Clock = FullsampSummary["clocks"][number];
type ZMask = {supported: string; in_band: string | null};
export type ZBitMasks = Partial<Record<keyof Profile["views"], Record<number, ZMask>>>;
type View = {
  label: string; reference?: boolean; clocks?: Clock[]; z?: Record<number, ZMask>; tuning?: string;
};
type Bit = {bit: number; count: number; outside: boolean};

const fields = [
  ["ID", "Spacecraft ID", 16], ["X", "X position", 64], ["Y", "Y position", 64],
  ["Z", "Z position · conditional constant signs", 64],
] as const;

function hexMask(value?: string): bigint | null {
  if (value == null || !/^(0x)?[0-9a-f]{1,16}$/i.test(value)) return null;
  return BigInt("0x" + value.replace(/^0x/i, ""));
}

function rowEvidence(view: View, field: Field, width: number): Bit[] | string {
  if (view.reference) {
    if (field === "Z") return "Comparable Z test unavailable";
    return reference.supported_counts_lsb0[field].map((count,bit) => ({bit,count,outside:false})).reverse();
  }
  if (!view.clocks) return "Bit masks unavailable";
  if (!view.clocks.length) return "No frame clock";
  if (field === "Z" && !view.z) return "Comparable Z test unavailable";
  if (field === "ID" && xyzTuning(view.tuning)) return "Nominal ID outside guarded band";
  const masks: bigint[] = [];
  let inBand = 0n;
  let hasBand = false;
  for (const clock of view.clocks) {
    let mask: bigint | null;
    if (field === "ID") mask = hexMask(clock.identity.id_mask);
    else if (field === "Z") {
      const ledger = view.z?.[clock.clock];
      mask = hexMask(ledger?.supported);
      const covered = hexMask(ledger?.in_band ?? undefined);
      if (covered != null) {hasBand = true; inBand |= covered;}
    } else {
      const fit = clock.motion.axes[field];
      mask = fit?.supported_bits ? hexMask(fit.supported_mask_hex) : 0n;
      if (mask == null && fit?.supported_indices?.length === fit?.supported_bits && fit?.supported_indices) {
        mask = fit.supported_indices.reduce((bits, position) => bits | (1n << BigInt(position)), 0n);
      }
    }
    if (mask == null) return "Bit masks unavailable";
    masks.push(mask);
  }
  if (field === "Z" && !hasBand) return "No clean frames for the Z test";
  return Array.from({length: width}, (_, column) => {
    const bit = width - 1 - column;
    const flag = 1n << BigInt(bit);
    return {bit, count: masks.filter(mask => (mask & flag) !== 0n).length,
      outside: field === "Z" && (inBand & flag) === 0n};
  });
}

const palette = [[243,246,250], [132,190,188], [37,135,126], [7,86,88], [4,49,57]];
function color(fraction: number) {
  const x = fraction * (palette.length - 1);
  const i = Math.min(Math.floor(x), palette.length - 2);
  return `rgb(${palette[i].map((a,j) => Math.round(a + (x-i)*(palette[i+1][j]-a))).join(",")})`;
}

async function savePng(svg: SVGSVGElement, burst: string) {
  const scale = 2;
  const image = new Image();
  const blob = new Blob([new XMLSerializer().serializeToString(svg)], {type:"image/svg+xml;charset=utf-8"});
  const url = URL.createObjectURL(blob);
  try {
    image.src = url;
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = svg.viewBox.baseVal.width * scale;
    canvas.height = svg.viewBox.baseVal.height * scale;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw Error();
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
    const png = await new Promise<Blob|null>(resolve => canvas.toBlob(resolve, "image/png"));
    if (!png) throw Error();
    const link = document.createElement("a");
    link.href = URL.createObjectURL(png);
    link.download = `${burst}-bit-support.png`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(link.href), 30_000);
  } finally { URL.revokeObjectURL(url); }
}

export function MinuteBitSupport({burst, primary, profile, zMasks}: {
  burst: string; primary?: FullsampSummary; profile?: Profile; zMasks?: ZBitMasks;
}) {
  const svg = useRef<SVGSVGElement>(null);
  const [error, setError] = useState(false);
  const grad = useId().replace(/:/g,"");
  const bitAlgorithm = primary?.algorithm_name ?? profile?.algorithm_comparison?.candidate ?? profile?.algorithm_name;
  const retainedBits = profile && bitAlgorithm !== profile.algorithm_name;
  const data: View[] = profile ? [{label:"Earlier 200 ms", reference:true}, ...profileWindows(
    profile, ["first_half", "second_half", "full"],
  ).map(({name,label,view}) => ({
    label, clocks: view.clocks, z: zMasks?.[name], tuning: profile.tuning,
  }))] : [{label:"Full 200 ms", clocks: primary?.clocks}];
  const width = 960, left = 171, right = 32, chartWidth = width-left-right;
  const rowHeight = 23, panelHeight = data.length*rowHeight+56;
  const legend = 64 + fields.length*panelHeight, height = legend+52;
  return <figure className="minute-bit-support" aria-label="Supported bit positions for this recording">
    <svg ref={svg} xmlns="http://www.w3.org/2000/svg" width={width} height={height}
      viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`ID and coordinate bit support for ${burst}`}
      fontFamily="Arial, sans-serif" fontSize={13} fill="#17303c">
      <title>Bit support by field and analysis window</title>
      <desc>Each cell shows the percentage of acquired clocks supporting a bit. Hover over a cell for its count.</desc>
      <rect width={width} height={height} fill="#fff"/>
      <text x={width/2} y={25} textAnchor="middle" fontSize={20} fontWeight="bold">
        {profile?.algorithm_comparison && !retainedBits ? "Spacecraft ID and coordinate bit support" :
          `${bitAlgorithm ?? "Recorded"} bit support`}
      </text>
      <text x={width/2} y={46} textAnchor="middle" fill="#455b65">{burst}
        {profile?.algorithm_comparison && profile.views.first_half
          ? ` · ${profile.algorithm_name} full window · ${profile.algorithm_comparison.baseline} halves and ${reference.recordings} earlier recordings`
          : profile && `  ·  Compared with ${reference.recordings} earlier 200 ms recordings`}</text>
      {fields.map(([field,title,bits], index) => {
        const y = 64+index*panelHeight;
        const cellWidth = chartWidth/bits;
        const ticks = bits === 16 ? [15,12,8,4,0] : [63,56,48,40,32,24,16,8,0];
        return <g key={field}>
          <text x={left} y={y+7} fontWeight="bold" fontSize={15}>{title}</text>
          {data.map((v,j) => {
            const top = y+15+j*rowHeight;
            const cells = rowEvidence(v,field,bits);
            const n = v.reference ? reference.clocks : v.clocks?.length;
            return <g key={v.label}>
              <text x={left-8} y={top+16} textAnchor="end">{v.label}{n != null && `  (n=${n})`}</text>
              {typeof cells === "string" ? <>
                <rect x={left} y={top} width={chartWidth} height={rowHeight-1} fill="#e7ecf0"/>
                <text x={left+chartWidth/2} y={top+16} textAnchor="middle" fill="#475969">{cells}</text>
              </> : cells.map(({bit,count,outside}, col) =>
                <rect key={bit} x={left+col*cellWidth} y={top} width={cellWidth} height={rowHeight-1}
                  fill={outside ? "#b6bdc8" : color(count/n!)}><title>
                  {`${v.label} · ${field}${bit} · ${outside ? "Outside the guarded band in every measured clean frame" : `${count}/${n} clocks supported`}`}
                </title></rect>)}
            </g>;
          })}
          {ticks.map(bit => <text key={bit} y={y+data.length*rowHeight+30}
            x={left+(bits-1-bit+.5)*cellWidth} textAnchor="middle" fontSize={12}>
            {bit === bits-1 ? `MSB ${bit}` : bit===0 ? "LSB 0" : bit}
          </text>)}
        </g>;
      })}
      <defs><linearGradient id={grad}>{palette.map((rgb,i) =>
        <stop key={i} offset={`${i*25}%`} stopColor={`rgb(${rgb.join(",")})`}/>)}</linearGradient></defs>
      <text x={left} y={legend}>Acquired clocks supporting the bit</text>
      <rect x={left} y={legend+7} width={chartWidth*.55} height={13} fill={`url(#${grad})`}/>
      {[0,25,50,75,100].map(value => <text key={value} x={left+chartWidth*.55*value/100} y={legend+36}
        textAnchor="middle" fontSize={12}>{value}%</text>)}
      <rect x={width-305} y={legend+7} width={15} height={13} fill="#b6bdc8"/>
      <text x={width-284} y={legend+19}>Outside observed clean-frame band</text>
    </svg>
    <figcaption>{profile && <p>Earlier 200 ms uses the fixed reference from <code>{reference.first_burst}</code> through <code>{reference.last_burst}</code>. The other rows use this recording.</p>}
      <button type="button" onClick={async () => {
      setError(false);
      if (svg.current) try { await savePng(svg.current, burst); } catch { setError(true); }
    }}>Download bit support PNG</button>
      {error && <span role="alert">PNG export failed. Please try again.</span>}
    </figcaption>
  </figure>;
}
