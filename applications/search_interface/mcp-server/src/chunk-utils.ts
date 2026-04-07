import type { Client } from "@elastic/elasticsearch";

// ── Types ───────────────────────────────────────────────────────────────────

export interface EsChunk {
  id: string;
  doc_id: string;
  content: string;
  hierarchy_path: string;
  chunk_type: string | null;
  chunk_index: number;
  heading_line_count: number;
  breadcrumb: string[];
  depth: number;
}

export interface TreeNode {
  hierarchy_path: string;
  chunk_type: string | null;
  content: string;
  depth: number;
  heading_line_count: number;
  breadcrumb_label: string;
  synthetic: boolean;
  children: TreeNode[];
}

export interface TreeEntry {
  path: string;
  chunk_type: string | null;
  preview: string;
  depth: number;
  children_count: number;
}

export interface ContextResult {
  target: { path: string; chunk_type: string | null; preview: string };
  parent: { path: string; chunk_type: string | null; preview: string } | null;
  siblings: { path: string; chunk_type: string | null; preview: string }[];
  children: { path: string; chunk_type: string | null; preview: string }[];
}

export interface ReadResult {
  target: { path: string; chunk_type: string | null; content: string };
  previous_sibling: { path: string; content: string } | null;
  next_sibling: { path: string; content: string } | null;
}

export interface BreadcrumbEntry {
  path: string;
  chunk_type: string | null;
  content: string;
}

// ── Fetch all chunks for a document ─────────────────────────────────────────

export async function fetchDocumentChunks(
  client: Client,
  docId: string,
  index: string
): Promise<EsChunk[]> {
  const resp = await client.search({
    index,
    size: 10000,
    query: { term: { row_key: docId } },
    sort: [{ chunk_index: "asc" }],
    _source: {
      includes: [
        "row_key",
        "content",
        "hierarchy_path",
        "chunk_type",
        "chunk_index",
        "heading_line_count",
        "breadcrumb",
      ],
    },
  });

  return resp.hits.hits.map((hit) => {
    const src = hit._source as Record<string, unknown>;
    const hierarchyPath = (src.hierarchy_path as string) ?? "";
    return {
      id: hit._id as string,
      doc_id: (src.row_key as string) ?? docId,
      content: (src.content as string) ?? "",
      hierarchy_path: hierarchyPath,
      chunk_type: (src.chunk_type as string) ?? null,
      chunk_index: (src.chunk_index as number) ?? 0,
      heading_line_count: (src.heading_line_count as number) ?? 0,
      breadcrumb: (src.breadcrumb as string[]) ?? [],
      depth: hierarchyPath ? hierarchyPath.split(".").length : 0,
    };
  });
}

// ── Tree building ───────────────────────────────────────────────────────────

const DOCUMENT_ROOT_PATH = "__document__";

function preview(content: string, maxLen = 100): string {
  const trimmed = content.trim().replace(/\s+/g, " ");
  return trimmed.length <= maxLen ? trimmed : trimmed.slice(0, maxLen) + "...";
}

function getPathPrefixes(path: string): string[] {
  const parts = path.split(".").filter(Boolean);
  const prefixes: string[] = [];
  let current = "";

  for (let i = 0; i < parts.length; i++) {
    current = i === 0 ? parts[i] : `${current}.${parts[i]}`;
    prefixes.push(current);
  }

  return prefixes;
}

function attachUniqueChild(parent: TreeNode, child: TreeNode): void {
  if (!parent.children.some((existing) => existing.hierarchy_path === child.hierarchy_path)) {
    parent.children.push(child);
  }
}

export function buildTree(chunks: EsChunk[]): TreeNode {
  const root: TreeNode = {
    hierarchy_path: DOCUMENT_ROOT_PATH,
    chunk_type: null,
    content: "",
    depth: -1,
    heading_line_count: 0,
    breadcrumb_label: "",
    synthetic: false,
    children: [],
  };

  const byPath = new Map<string, TreeNode>();
  byPath.set(DOCUMENT_ROOT_PATH, root);

  // Sort by chunk_index for stable ordering
  const sorted = [...chunks].sort((a, b) => a.chunk_index - b.chunk_index);

  for (const chunk of sorted) {
    const path = chunk.hierarchy_path || DOCUMENT_ROOT_PATH;
    if (path === DOCUMENT_ROOT_PATH) continue;

    let parent = root;
    const prefixes = getPathPrefixes(path);

    for (let i = 0; i < prefixes.length; i++) {
      const prefix = prefixes[i];
      const isLeaf = i === prefixes.length - 1;

      let node = byPath.get(prefix);
      const breadcrumbLabel = chunk.breadcrumb[i] ?? "";
      if (!node) {
        node = {
          hierarchy_path: prefix,
          chunk_type: isLeaf ? chunk.chunk_type : null,
          content: isLeaf ? chunk.content : "",
          depth: prefix.split(".").length - 1,
          heading_line_count: isLeaf ? chunk.heading_line_count : 0,
          breadcrumb_label: isLeaf ? "" : breadcrumbLabel,
          synthetic: !isLeaf,
          children: [],
        };
        byPath.set(prefix, node);
      } else if (isLeaf) {
        node.chunk_type = chunk.chunk_type;
        node.content = chunk.content;
        node.depth = chunk.depth;
        node.heading_line_count = chunk.heading_line_count;
        node.breadcrumb_label = "";
        node.synthetic = false;
      } else if (!node.breadcrumb_label && breadcrumbLabel) {
        node.breadcrumb_label = breadcrumbLabel;
      }

      attachUniqueChild(parent, node);
      parent = node;
    }
  }

  return root;
}

// ── Navigation operations ───────────────────────────────────────────────────

function findNode(root: TreeNode, path: string): TreeNode | null {
  if (root.hierarchy_path === path) return root;
  for (const child of root.children) {
    const found = findNode(child, path);
    if (found) return found;
  }
  return null;
}

function findParent(root: TreeNode, targetPath: string): TreeNode | null {
  if (targetPath === DOCUMENT_ROOT_PATH) return null;
  const lastDot = targetPath.lastIndexOf(".");
  const parentPath = lastDot === -1 ? DOCUMENT_ROOT_PATH : targetPath.substring(0, lastDot);
  return findNode(root, parentPath);
}

function extractBreadcrumbLabel(node: TreeNode | null): string {
  if (!node) return "";
  if (node.breadcrumb_label) return node.breadcrumb_label;

  const lines = node.content
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);

  if (lines.length === 0) return "";

  if (node.heading_line_count > 0) {
    return lines.slice(0, node.heading_line_count).join(" ");
  }

  return lines[0];
}

function resolveBreadcrumbContent(root: TreeNode, path: string): string {
  let node = findNode(root, path);

  while (node) {
    const label = extractBreadcrumbLabel(node);
    if (label) return preview(label);
    node = findParent(root, node.hierarchy_path);
  }

  return "";
}

export function getContext(root: TreeNode, targetPath: string): ContextResult | null {
  const target = findNode(root, targetPath || DOCUMENT_ROOT_PATH);
  if (!target) return null;

  const parent = findParent(root, target.hierarchy_path);
  const siblings = parent ? parent.children.filter((c) => c.hierarchy_path !== target.hierarchy_path) : [];

  return {
    target: { path: target.hierarchy_path, chunk_type: target.chunk_type, preview: preview(target.content) },
    parent: parent
      ? { path: parent.hierarchy_path, chunk_type: parent.chunk_type, preview: preview(parent.content) }
      : null,
    siblings: siblings.map((s) => ({
      path: s.hierarchy_path,
      chunk_type: s.chunk_type,
      preview: preview(s.content),
    })),
    children: target.children.map((c) => ({
      path: c.hierarchy_path,
      chunk_type: c.chunk_type,
      preview: preview(c.content),
    })),
  };
}

export function getTreeFlat(root: TreeNode): TreeEntry[] {
  const entries: TreeEntry[] = [];

  function walk(node: TreeNode, depth: number): void {
    // Skip the synthetic root in output
    if (node.hierarchy_path !== DOCUMENT_ROOT_PATH) {
      entries.push({
        path: node.hierarchy_path,
        chunk_type: node.chunk_type,
        preview: preview(node.content),
        depth,
        children_count: node.children.length,
      });
    }
    for (const child of node.children) {
      walk(child, depth + 1);
    }
  }

  walk(root, 0);
  return entries;
}

export function readChunk(
  root: TreeNode,
  targetPath: string,
  chunks: EsChunk[]
): ReadResult | null {
  const target = findNode(root, targetPath || DOCUMENT_ROOT_PATH);
  if (!target) return null;

  const parent = findParent(root, target.hierarchy_path);
  const siblings = parent ? parent.children : [];
  const idx = siblings.findIndex((s) => s.hierarchy_path === target.hierarchy_path);

  const prev = idx > 0 ? siblings[idx - 1] : null;
  const next = idx >= 0 && idx < siblings.length - 1 ? siblings[idx + 1] : null;

  return {
    target: { path: target.hierarchy_path, chunk_type: target.chunk_type, content: target.content },
    previous_sibling: prev
      ? { path: prev.hierarchy_path, content: prev.content }
      : null,
    next_sibling: next
      ? { path: next.hierarchy_path, content: next.content }
      : null,
  };
}

export function getBreadcrumb(root: TreeNode, targetPath: string): BreadcrumbEntry[] | null {
  const target = findNode(root, targetPath || DOCUMENT_ROOT_PATH);
  if (!target) return null;

  const trail: BreadcrumbEntry[] = [];

  if (targetPath === DOCUMENT_ROOT_PATH) {
    trail.push({ path: DOCUMENT_ROOT_PATH, chunk_type: root.chunk_type, content: "(document root)" });
    return trail;
  }

  // Walk from root through each prefix
  trail.push({ path: DOCUMENT_ROOT_PATH, chunk_type: root.chunk_type, content: "(document root)" });

  const parts = targetPath.split(".");
  let current = "";
  for (let i = 0; i < parts.length; i++) {
    current = i === 0 ? parts[i] : `${current}.${parts[i]}`;
    const node = findNode(root, current);
    if (node) {
      trail.push({
        path: node.hierarchy_path,
        chunk_type: node.chunk_type,
        content: resolveBreadcrumbContent(root, node.hierarchy_path),
      });
    }
  }

  return trail;
}
