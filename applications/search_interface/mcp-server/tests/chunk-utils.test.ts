import assert from "node:assert/strict";
import test from "node:test";

import { buildTree, getBreadcrumb, getContext, getTreeFlat, type EsChunk } from "../src/chunk-utils.js";

function makeChunk(overrides: Partial<EsChunk> & Pick<EsChunk, "hierarchy_path" | "chunk_index">): EsChunk {
  const { hierarchy_path, chunk_index, ...rest } = overrides;
  return {
    id: hierarchy_path,
    doc_id: "doc-1",
    content: "",
    hierarchy_path,
    chunk_type: null,
    chunk_index,
    heading_line_count: 0,
    breadcrumb: [],
    depth: hierarchy_path.split(".").length,
    ...rest,
  };
}

test("buildTree creates the full synthetic ancestor chain for deep paths", () => {
  const tree = buildTree([
    makeChunk({
      hierarchy_path: "1.0.2.0",
      chunk_index: 1,
      content: "Leaf content",
      chunk_type: "section",
    }),
  ]);

  assert.deepEqual(
    getTreeFlat(tree).map((entry) => ({ path: entry.path, depth: entry.depth, children_count: entry.children_count })),
    [
      { path: "1", depth: 1, children_count: 1 },
      { path: "1.0", depth: 2, children_count: 1 },
      { path: "1.0.2", depth: 3, children_count: 1 },
      { path: "1.0.2.0", depth: 4, children_count: 0 },
    ]
  );
});

test("buildTree upgrades a synthetic node when its real chunk arrives later", () => {
  const tree = buildTree([
    makeChunk({
      hierarchy_path: "1.0.2.0",
      chunk_index: 1,
      content: "Leaf content",
      chunk_type: "paragraph",
    }),
    makeChunk({
      hierarchy_path: "1.0.2",
      chunk_index: 2,
      content: "Parent title\nParent body",
      chunk_type: "section",
      heading_line_count: 1,
    }),
  ]);

  const context = getContext(tree, "1.0.2");
  assert.ok(context);
  assert.equal(context.target.path, "1.0.2");
  assert.equal(context.target.chunk_type, "section");
  assert.equal(context.target.preview, "Parent title Parent body");
  assert.deepEqual(
    context.children.map((child) => child.path),
    ["1.0.2.0"]
  );
});

test("getBreadcrumb uses descendant breadcrumb labels for synthetic ancestors", () => {
  const tree = buildTree([
    makeChunk({
      hierarchy_path: "1.0.2.0",
      chunk_index: 1,
      content: "Clause 10.2.15 Environment\nBody text",
      chunk_type: "clause",
      heading_line_count: 1,
      breadcrumb: ["Clause 10", "Clause 10.2", "Clause 10.2.15"],
    }),
  ]);

  const breadcrumb = getBreadcrumb(tree, "1.0.2.0");
  assert.ok(breadcrumb);
  assert.deepEqual(
    breadcrumb.map((entry) => ({ path: entry.path, content: entry.content })),
    [
      { path: "__document__", content: "(document root)" },
      { path: "1", content: "Clause 10" },
      { path: "1.0", content: "Clause 10.2" },
      { path: "1.0.2", content: "Clause 10.2.15" },
      { path: "1.0.2.0", content: "Clause 10.2.15 Environment" },
    ]
  );
});
