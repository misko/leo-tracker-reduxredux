import {cleanup, render, screen, within} from "@testing-library/react";
import {afterEach, expect, it, vi} from "vitest";
import {MinuteBursts} from "./MinuteBursts";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it.each([true, false])("uses the primary pipeline for history, clock results and the default plot (qualified=%s)", async qualified => {
  const id = "20261201T120000Z-01";
  const primary = {algorithm_name: "FULLSAMP02", confirmed_ids: qualified ? [7] : [],
    bits_png: "fullsamp-bits.png", status: "measured",
    clocks: [{clock: 1, identity: {id_word: qualified ? 7 : null, id_bits: qualified ? 16 : 4,
      id_ones: "0x03", id_mask: "0x0f", conflict: false}, motion: {status: "analyzed",
      axes: {X: {supported_bits: 17, changing_bits: 4, midpoint_m: 123500, velocity_mps: -30.5, quality_passes: false},
             Y: {supported_bits: 22, changing_bits: 8, midpoint_m: -80000, velocity_mps: 22, quality_passes: true}}}}]};
  const row = {id, status: "analyzed", scheduled_utc_ns: 1e12, attempts: 1, fullsamp: primary, confirmed_ids: [1128],
    velocity_prior: {method: "all64-velocity-prior-v1", algorithm_name: "FULLSAMP01", status: "measured", supported_by_clock: [{clock: 1, x: 49, y: 47}]}};
  const detail = {...row, report: {fullsamp: primary, velocity_prior: row.velocity_prior, clocks: [],
    artifacts: [{name: "clock-01-recovery-bits.png", kind: "png", label: "Legacy plot"},
                {name: primary.bits_png, kind: "png", label: "Primary ID and motion bits"}]}};
  vi.stubGlobal("fetch", vi.fn(async (url: string) => ({ok: true, json: async () => url.includes("?") ? {items: [row]} : detail})));
  render(<MinuteBursts/>);
  const panel = within(await screen.findByRole("region", {name: "FULLSAMP02"}));
  expect(panel.getByRole("row", {name: "X 17 4 123.5 -30.5 Failed"})).toBeInTheDocument();
  expect(panel.getByText(qualified ? /16 of 16 ID bits supported/ : /4 of 16 ID bits supported.*0x0f/)).toBeInTheDocument();
  expect(screen.getByRole("img", {name: "Primary ID and motion bits"})).toHaveAttribute("src", expect.stringContaining(primary.bits_png));
  const history = screen.getByRole("table", {name: ""});
  expect(within(history).getByText("17 / 22")).toBeInTheDocument();
  expect(within(history).queryByText("1128")).toBeNull();
  expect(within(history).queryByText("7") !== null).toBe(qualified);
  expect(screen.getByText("FULLSAMP01 comparison")).toBeInTheDocument();
});
