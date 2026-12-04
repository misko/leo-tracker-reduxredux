// @vitest-environment node
import {createHash} from "node:crypto";
import {readFileSync} from "node:fs";
import {expect, it} from "vitest";

const assets = {
  "distributions.png":"949de6286ef03f7f42dd6842a0188b9379067413dcce5472aa1d2698cc788803",
  "gains-by-bit.png":"34e340c98836226f3f3d37e62ab4973ca6cfc5f49ddd93b95a9f6b4857d48983",
  "known-words-and-rooftop-controls.png":"78da04228ff0d18eeee0eb0efb887f983b7ffd85c52dc2f5997612d373f169d0",
  "candidate-scorecard.csv":"f0f3df13deb506a774bb50536483ec62172ed524d5e3f7b15c807eeedffc7c04",
};

it.each(Object.entries(assets))("publishes the frozen FS04 comparison %s", (name, expected) => {
  const bytes = readFileSync(new URL("./public/reports/fullsamp-fs04/" + name, import.meta.url));
  expect(createHash("sha256").update(bytes).digest("hex")).toBe(expected);
});
