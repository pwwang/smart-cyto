import { describe, expect, it } from "vitest";
import {
  displayPaths,
  formatMessageText,
  renderUrlDirectives,
} from "./message-display";

const UID = "00000000000000000000000000000000";
const SID = "7c768219-4382-4171-aa5c-d8306148b7d8";
const REPO = "/home/user/github/smart-cyto";
const SESSION = `${REPO}/workdir/users/${UID}/.smart-cyto/${SID}`;
const IMG = `http://localhost:3000/resource${SESSION}/seurat_analysis-output/276.png`;

describe("displayPaths", () => {
  it("strips a session directory prefix (the reported example)", () => {
    expect(displayPaths(`samples.tsv: ${SESSION}/samples.tsv`)).toBe(
      "samples.tsv: samples.tsv"
    );
  });

  it("strips the prefix from a figure path", () => {
    expect(displayPaths(`${SESSION}/seurat_analysis-output/276.png`)).toBe(
      "seurat_analysis-output/276.png"
    );
  });

  it("renders the session directory itself as .", () => {
    expect(displayPaths(SESSION)).toBe(".");
  });

  it("shortens any other repo path to a repo-relative path", () => {
    expect(displayPaths(`${REPO}/docs/design/data-object-lifecycle.md`)).toBe(
      "docs/design/data-object-lifecycle.md"
    );
  });

  it("keeps workdir paths outside .smart-cyto repo-relative", () => {
    expect(
      displayPaths(`${REPO}/workdir/users/${UID}/prepared-data/x.tsv`)
    ).toBe(`workdir/users/${UID}/prepared-data/x.tsv`);
  });

  it("never rewrites a /resource/ URL", () => {
    const url = `/resource${SESSION}/seurat_analysis-output/276.png`;
    expect(displayPaths(url)).toBe(url);
  });

  it("leaves a scheme-prefixed URL byte-identical", () => {
    const url = `https://example.com${SESSION}/samples.tsv`;
    expect(displayPaths(`see ${url} for details`)).toBe(
      `see ${url} for details`
    );
  });

  it("leaves a markdown link target starting with /resource/ alone", () => {
    const md = `![figure](/resource${SESSION}/seurat_analysis-output/276.png)`;
    expect(displayPaths(md)).toBe(md);
  });

  it("leaves unrelated absolute paths alone", () => {
    expect(displayPaths("R lives in /usr/lib/R")).toBe("R lives in /usr/lib/R");
  });

  it("is idempotent", () => {
    const once = displayPaths(`a ${SESSION}/x.tsv and ${REPO}/README.md`);
    expect(displayPaths(once)).toBe(once);
  });
});

describe("renderUrlDirectives", () => {
  it("renders a backticked image URL as a markdown image, URL byte-identical", () => {
    expect(renderUrlDirectives(`This image did not display: @url:\`${IMG}\``)).toBe(
      `This image did not display: ![figure](${IMG})`
    );
  });

  it("renders a bare image URL as a markdown image", () => {
    expect(renderUrlDirectives(`@url:${IMG}`)).toBe(`![figure](${IMG})`);
  });

  it("recognises an image extension before a query string", () => {
    expect(renderUrlDirectives("@url:`http://x/plot.PNG?w=1`")).toBe(
      "![figure](http://x/plot.PNG?w=1)"
    );
  });

  it("renders a non-image URL as a markdown link", () => {
    expect(
      renderUrlDirectives("@url:http://localhost:3000/qc_report.html")
    ).toBe(
      "[http://localhost:3000/qc_report.html](http://localhost:3000/qc_report.html)"
    );
  });

  it("does not fire inside a fenced code block", () => {
    const text = "```\n@url:`http://x/276.png`\n```";
    expect(renderUrlDirectives(text)).toBe(text);
  });

  it("does not touch an already-valid markdown image", () => {
    const md = `![figure](${IMG})`;
    expect(renderUrlDirectives(md)).toBe(md);
  });

  it("is idempotent", () => {
    const once = renderUrlDirectives(`@url:\`${IMG}\``);
    expect(renderUrlDirectives(once)).toBe(once);
  });
});

describe("formatMessageText", () => {
  it("formats paths and directives in one pass", () => {
    expect(
      formatMessageText(`Saved to ${SESSION}/samples.tsv. @url:\`${IMG}\``)
    ).toBe(`Saved to samples.tsv. ![figure](${IMG})`);
  });
});
