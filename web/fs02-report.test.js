// @vitest-environment node
import {createHash} from "node:crypto";
import {readFileSync} from "node:fs";
import {expect, it} from "vitest";

const hashes = {
  "manifest.json":"5a96aaec1888e4976416f30e13aa4e2655468584b043fabed1ce0d719fb0f846",
  "method-distributions.png":"e4f2dfb2a7ce4cf175e8d138c0490e626a23b60edada19cddedbbbbf8e0e4479",
  "gains-by-frame-count.png":"85a1ef5d489e2dadf92f2342ab3e78d7f3c0363616f40d62237fc819ddaec7ea",
  "bit-support-by-method.png":"9694d210bad4347b7d533f57e6270fd1fc10582d99298ccd0789affc167613e1",
};

it.each(Object.entries(hashes))("publishes the exact frozen FS02 artifact %s", (name,sha) => {
  const bytes=readFileSync(new URL("./public/reports/fullsamp-fs02/"+name,import.meta.url));
  expect(createHash("sha256").update(bytes).digest("hex")).toBe(sha);
});
