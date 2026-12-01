"""Render provisional per-frame X decisions and their phase scores as a local HTML table."""

from html import escape
from pathlib import Path

_STYLES = """
* { box-sizing: border-box }
body { margin: 0; color: #192e3c; background: #fafcfc; font: 1rem/1.45 Inter, Arial, sans-serif }
main { padding: 1rem clamp(.65rem, 2vw, 2rem) }
h1 { margin: 0; font-size: clamp(1.3rem, 2.6vw, 1.9rem) }
p { margin: .4rem 0; max-width: 95ch }
label { display: inline-block; margin: .3rem 0 .6rem }
select { padding: .25rem; color: inherit; font: inherit }
.table-wrap { max-height: 72vh; overflow: auto; border: 1px solid #aebdc5; background: white }
.table-wrap:focus-visible { outline: 3px solid #006e82; outline-offset: 2px }
table { border-spacing: 0; font-variant-numeric: tabular-nums; white-space: nowrap }
th, td { padding: .32rem .5rem; border-right: 1px solid #dce5e8;
  border-bottom: 1px solid #dce5e8; text-align: center; font-weight: normal }
thead th { position: sticky; z-index: 2; top: 0; color: white; background: #263f50 }
th:first-child { position: sticky; left: 0; z-index: 1; background: #eaf1f3;
  box-shadow: 1px 0 0 #aebdc5 }
thead th:first-child { z-index: 3; background: #263f50 }
tbody tr:hover td { background: #f2f7fa }
td.hex { font-family: ui-monospace, monospace }
td.bit { min-width: 3.85rem }
.score, .time { display: block; color: #4b606c; font-size: .8rem }
[hidden], .rank, .strength, .show-rank .phase, .show-strength .phase { display: none }
.show-rank .rank { display: block }
.show-strength .strength { display: block }
.bit b { color: #16475a }
.off { color: #70441b }
.on { color: #005b53 }
"""

_NAV = """
<label hidden id="jump">Jump to
  <select id="column" aria-label="Jump to column"></select>
</label>
<label hidden id="score-switch">Value beneath each bit
  <select id="score-mode"><option value="phase">Phase alignment (0–1)</option>
  <option value="rank">Wrong-symbol percentile (0–100)</option></select>
</label>
"""

_JUMP = """
<script>
const select = document.getElementById('column');
const wrap = document.querySelector('.table-wrap');
const fixed = document.querySelector('thead th');
select.add(new Option('Frame details', ''));
for (let bit = 63; bit >= 0; bit -= 8) {
  select.add(new Option('X' + bit + ' to X' + (bit - 7), 'bit-' + bit));
}
select.addEventListener('change', () => {
  const column = document.getElementById(select.value);
  wrap.scrollLeft = column ? (column.getBoundingClientRect().left
      - wrap.getBoundingClientRect().left + wrap.scrollLeft - fixed.offsetWidth - 1) : 0;
});
document.getElementById('jump').hidden = false;
document.getElementById('score-mode').addEventListener('change', (event) => {
  wrap.classList.toggle('show-rank', event.target.value === 'rank');
  wrap.classList.toggle('show-strength', event.target.value === 'strength');
});
document.getElementById('score-switch').hidden = false;
</script>
"""


def _check(value, passed="Pass", failed="Fail"):
    if value is None:
        return "<td>Untested</td>"
    return f'<td class="on">{passed}</td>' if value else f'<td class="off">{failed}</td>'


def _row(row):
    raw = row["raw_x_hex"]
    cells = [
        '<tr><th scope="row">',
        escape(str(row["frame_slot"])),
        f'<span class="time">{row["time_ms"]:.6f} ms</span></th>',
        f'<td class="hex">{escape(str(raw)) if raw is not None else "—"}</td>',
        _check(row["record_marker_passed"]),
        _check(row["x_phase_passed"]),
        _check(row["stack_eligible"], "Included", "Excluded"),
    ]
    for bit in reversed(range(64)):
        value = row[f"x{bit:02d}_bit"]
        score = row[f"x{bit:02d}_phase_score"]
        if value is None and score is None:
            cells.append('<td class="bit" aria-label="No measurement">—</td>')
            continue
        if value not in (0, 1) or score is None or not 0 <= score <= 1:
            raise ValueError(f"invalid bit or phase score for X{bit}")
        percentile = row.get(f"x{bit:02d}_control_percentile")
        if percentile is not None and not 0 <= percentile <= 100:
            raise ValueError(f"invalid control percentile for X{bit}")
        rank = "—" if percentile is None else f"{percentile:.1f}"
        matched = row.get(f"x{bit:02d}_matched_rank")
        strength = (
            f' <span class="score strength">{int(matched)}</span>' if matched is not None else ""
        )
        cells.append(
            f'<td class="bit" title="Phase alignment {score:.3f}; wrong-symbol percentile {rank}">'
            f'<b>{int(value)}</b> <span class="score phase">{score:.3f}</span>'
            f' <span class="score rank">{rank}</span>{strength}</td>'
        )
    return "".join(cells) + "</tr>"


def write_view(path: Path, rows, *, observation="", method="") -> None:
    """Write one row per input frame, with X63 on the left and X0 on the right."""
    rows = list(rows)
    qualified = sum(bool(r["record_marker_passed"] and r["x_phase_passed"]) for r in rows)
    title = "Per-frame X bits" + (f" · {escape(observation)}" if observation else "")
    headers = "".join(f'<th scope="col" id="bit-{k}">X{k}</th>' for k in reversed(range(64)))
    nav = _NAV
    rank_help = ""
    if rows and "x00_matched_rank" in rows[0]:
        nav = nav.replace(
            "Wrong-symbol percentile (0–100)</option>",
            "Wrong-symbol percentile (0–100)</option>"
            '<option value="strength">Within-frame matched strength rank</option>',
        )
        rank_help = (
            "<p>The matched strength rank combines amplitude and phase alignment. "
            "Rank 1 is the strongest measured X bit in this frame.</p>"
        )
    parts = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{title}</title>",
        f"<style>{_STYLES}</style></head><body><main>",
        f"<h1>{title}</h1>",
        f"<p>{escape(method)}</p>" if method else "",
        f"<p>{len(rows)} frames · 64 bit positions · X63 (most significant) to X0</p>",
        f"<p>Under the 24-byte directory assumption, {qualified} of {len(rows)} frames passed "
        "both the record-marker and X-phase checks.</p>",
        '<p id="reading">Each cell shows a provisional bit above its phase-alignment score. '
        "A score near 1 places the tone close to the chosen binary phase. A score near 0 "
        "places it close to the boundary between 0 and 1. The probability of a correct "
        "bit is uncalibrated. The optional percentile ranks that phase alignment against "
        "the same bit on a different OFDM symbol in clean frames from the other random folds. "
        "A dash means the measurement was unavailable.</p>",
        rank_help,
        nav,
        '<div class="table-wrap" tabindex="0" role="region" aria-label="Scrollable X bit table">',
        '<table aria-label="X bits by frame" aria-describedby="reading"><thead><tr>',
        '<th scope="col">Frame slot<br>(0-based)</th><th scope="col">Raw X (hex)</th>',
        '<th scope="col">Record marker</th><th scope="col">X phase check</th>',
        f'<th scope="col">Stack use</th>{headers}</tr></thead><tbody>',
    ]
    parts.extend(_row(row) for row in rows)
    parts.extend(["</tbody></table></div>", _JUMP, "</main></body></html>"])
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
