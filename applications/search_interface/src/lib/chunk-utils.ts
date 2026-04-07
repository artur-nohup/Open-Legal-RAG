import {
  ChunkerDocument,
  ChunkNavigation,
  ChunkOutput,
  NavigationNode,
} from "./types";

export const DOCUMENT_ROOT_PATH = "__document__";

const treeCache = new Map<string, NavigationNode>();

function parsePath(path: string): string[] {
  return path.split(".").filter(Boolean);
}

function getPathPrefixes(path: string): string[] {
  const parts = parsePath(path);
  const prefixes: string[] = [];
  let current = "";
  for (let i = 0; i < parts.length; i++) {
    current = i === 0 ? parts[i] : `${current}.${parts[i]}`;
    prefixes.push(current);
  }
  return prefixes;
}

function getParentPath(path: string): string | null {
  if (path === DOCUMENT_ROOT_PATH) return null;
  const lastDot = path.lastIndexOf(".");
  if (lastDot === -1) return DOCUMENT_ROOT_PATH;
  return path.substring(0, lastDot);
}

function sortNodes(a: NavigationNode, b: NavigationNode): number {
  if (a.start_line !== b.start_line) return a.start_line - b.start_line;
  if (a.end_line !== b.end_line) return a.end_line - b.end_line;
  return a.hierarchy_path.localeCompare(b.hierarchy_path, undefined, {
    numeric: true,
  });
}

function createNodeFromChunk(chunk: ChunkOutput): NavigationNode {
  return {
    ...chunk,
    is_synthetic: chunk.is_synthetic ?? false,
    content_source: chunk.content_source ?? "stored",
    rule_type: chunk.rule_type ?? null,
    pattern_used: chunk.pattern_used ?? null,
    chunk_type: chunk.chunk_type ?? null,
    children: [],
  };
}

function createSyntheticNode(
  hierarchyPath: string,
  depth: number,
  startLine: number,
  endLine: number
): NavigationNode {
  return {
    content: "",
    start_line: startLine,
    end_line: endLine,
    depth,
    hierarchy_path: hierarchyPath,
    is_synthetic: true,
    content_source: "missing",
    rule_type: null,
    pattern_used: null,
    chunk_type: null,
    children: [],
  };
}

function attachUniqueChild(parent: NavigationNode, child: NavigationNode): void {
  if (!parent.children.some((c) => c.hierarchy_path === child.hierarchy_path)) {
    parent.children.push(child);
  }
}

function aggregateChildContent(node: NavigationNode): string {
  return node.children
    .map((child) => child.content.trim())
    .filter(Boolean)
    .join("\n\n");
}

function buildTreeFromFlatChunks(doc: ChunkerDocument): NavigationNode {
  const lines = (doc.original_text ?? "").split(/\r?\n/);
  const root: NavigationNode = {
    content: doc.original_text ?? "",
    start_line: lines.length > 0 ? 1 : 0,
    end_line: lines.length,
    depth: -1,
    hierarchy_path: DOCUMENT_ROOT_PATH,
    is_synthetic: true,
    content_source: doc.original_text?.trim() ? "reconstructed" : "missing",
    rule_type: null,
    pattern_used: null,
    chunk_type: null,
    children: [],
  };

  const byPath = new Map<string, NavigationNode>();
  byPath.set(DOCUMENT_ROOT_PATH, root);

  const sortedChunks = [...doc.chunks].sort((a, b) => {
    if (a.start_line !== b.start_line) return a.start_line - b.start_line;
    if (a.end_line !== b.end_line) return a.end_line - b.end_line;
    return a.depth - b.depth;
  });

  for (const chunk of sortedChunks) {
    const prefixes = getPathPrefixes(chunk.hierarchy_path);
    if (prefixes.length === 0) continue;

    let parent = root;
    for (let i = 0; i < prefixes.length; i++) {
      const prefix = prefixes[i];
      const isLeaf = i === prefixes.length - 1;

      let node = byPath.get(prefix);
      if (!node) {
        node = isLeaf
          ? createNodeFromChunk(chunk)
          : createSyntheticNode(prefix, i, chunk.start_line, chunk.end_line);
        byPath.set(prefix, node);
      } else if (isLeaf) {
        node.content = chunk.content;
        node.start_line = chunk.start_line;
        node.end_line = chunk.end_line;
        node.depth = chunk.depth;
        node.is_synthetic = chunk.is_synthetic ?? false;
        node.content_source = chunk.content_source ?? "stored";
        node.rule_type = chunk.rule_type ?? node.rule_type ?? null;
        node.pattern_used = chunk.pattern_used ?? node.pattern_used ?? null;
        node.chunk_type = chunk.chunk_type ?? node.chunk_type ?? null;
      } else {
        node.start_line = Math.min(node.start_line, chunk.start_line);
        node.end_line = Math.max(node.end_line, chunk.end_line);
      }

      if (!isLeaf) {
        node.depth = i;
      }

      attachUniqueChild(parent, node);
      parent = node;
    }
  }

  const fillContentAndSort = (node: NavigationNode): void => {
    for (const child of node.children) {
      fillContentAndSort(child);
    }

    if (!node.content.trim()) {
      const hasLineWindow =
        node.start_line > 0 &&
        node.end_line >= node.start_line &&
        lines.length > 0;
      if (hasLineWindow) {
        const start = Math.max(1, node.start_line);
        const end = Math.min(lines.length, node.end_line);
        if (end >= start) {
          node.content = lines.slice(start - 1, end).join("\n");
          node.content_source = "reconstructed";
        }
      }

      if (!node.content.trim()) {
        const aggregatedChildContent = aggregateChildContent(node);
        if (aggregatedChildContent) {
          node.content = aggregatedChildContent;
          node.content_source = "reconstructed";
        }
      }
    }

    if (node.chunk_type === null && node.children.length > 0) {
      const childTypes = new Set(
        node.children
          .map((child) => child.chunk_type)
          .filter((type): type is string => Boolean(type))
      );
      if (childTypes.size === 1) {
        node.chunk_type = [...childTypes][0];
      }
    }

    node.children.sort(sortNodes);
  };

  fillContentAndSort(root);

  if (root.start_line === 0 && root.children.length > 0) {
    root.start_line = root.children[0].start_line;
    root.end_line = root.children[root.children.length - 1].end_line;
  }

  return root;
}

function getDocumentTree(doc: ChunkerDocument): NavigationNode {
  const cacheKey = `${doc.index_name ?? "default"}:${doc.doc_id}`;
  const cached = treeCache.get(cacheKey);
  if (cached) return cached;
  const tree = buildTreeFromFlatChunks(doc);
  treeCache.set(cacheKey, tree);
  return tree;
}

export function findChunkByPath(
  root: NavigationNode,
  path: string
): NavigationNode | null {
  if (root.hierarchy_path === path) return root;
  for (const child of root.children) {
    const found = findChunkByPath(child, path);
    if (found) return found;
  }
  return null;
}

// Build full navigation context for a chunk path.
export function getChunkNavigation(
  doc: ChunkerDocument,
  targetPath: string,
  documentTitle: string,
  indexName: string
): ChunkNavigation | null {
  const root = getDocumentTree(doc);
  const current = findChunkByPath(root, targetPath);
  if (!current) return null;

  const breadcrumb: NavigationNode[] = [root];
  if (targetPath !== DOCUMENT_ROOT_PATH) {
    for (const prefix of getPathPrefixes(targetPath)) {
      const node = findChunkByPath(root, prefix);
      if (node) breadcrumb.push(node);
    }
  }

  const parentPath = getParentPath(targetPath);
  const parent = parentPath ? findChunkByPath(root, parentPath) : null;

  const siblings = parent ? parent.children : [];
  const currentIndex = siblings.findIndex(
    (node) => node.hierarchy_path === current.hierarchy_path
  );
  const previousSibling =
    currentIndex > 0 ? siblings[currentIndex - 1] : null;
  const nextSibling =
    currentIndex >= 0 && currentIndex < siblings.length - 1
      ? siblings[currentIndex + 1]
      : null;

  return {
    current,
    parent,
    previousSibling,
    nextSibling,
    breadcrumb,
    documentTitle,
    docId: doc.doc_id,
    indexName,
  };
}
