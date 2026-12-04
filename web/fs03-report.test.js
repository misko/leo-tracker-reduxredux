// @vitest-environment node
import {createHash} from "node:crypto";
import {readFileSync} from "node:fs";
import {expect, it} from "vitest";

const root = new URL("./public/reports/fullsamp-fs03/", import.meta.url);
const manifest = JSON.parse(readFileSync(new URL("results-seal.json", root), "utf8"));
const gallery = readFileSync(new URL("./src/MinuteFs03Benchmark.tsx", import.meta.url), "utf8");

it("includes every sealed FS03 figure with the archived bytes", () => {
  const figures = Object.entries(manifest.sha256).filter(([name]) => name.endsWith(".png"));
  expect(figures).toHaveLength(7);
  for (const [name, hash] of figures) {
    expect(gallery).toContain('"' + name + '"');
    expect(createHash("sha256").update(readFileSync(new URL(name, root))).digest("hex")).toBe(hash);
  }
});
