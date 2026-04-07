import type { Chunk } from "./types";

function splitHierarchyPath(path: string): string[] {
  return path.split(".").filter(Boolean);
}

function getPathPrefixes(path: string): string[] {
  const parts = splitHierarchyPath(path);
  const prefixes: string[] = [];
  let current = "";

  for (let i = 0; i < parts.length; i++) {
    current = i === 0 ? parts[i] : `${current}.${parts[i]}`;
    prefixes.push(current);
  }

  return prefixes;
}

function attachUniqueChild(parent: Chunk, child: Chunk): void {
  if (!parent.children) {
    parent.children = [];
  }

  if (!parent.children.some((existing) => existing.hierarchy_path === child.hierarchy_path)) {
    parent.children.push(child);
  }
}

function sortChunks(a: Chunk, b: Chunk): number {
  if (a.start_line !== b.start_line) return a.start_line - b.start_line;
  if (a.end_line !== b.end_line) return a.end_line - b.end_line;

  return a.hierarchy_path.localeCompare(b.hierarchy_path, undefined, {
    numeric: true,
  });
}

function createSyntheticChunk(
  hierarchyPath: string,
  startLine: number,
  endLine: number
): Chunk {
  return {
    content: "",
    start_line: startLine,
    end_line: endLine,
    depth: getChunkDepthFromPath(hierarchyPath),
    hierarchy_path: hierarchyPath,
    rule_type: null,
    pattern_used: null,
    chunk_type: null,
    children: [],
  };
}

function normalizeChunk(chunk: Chunk): Chunk {
  return {
    ...chunk,
    depth: getChunkDepth(chunk),
    rule_type: chunk.rule_type ?? null,
    pattern_used: chunk.pattern_used ?? null,
    children: chunk.children ? chunk.children.map(normalizeChunk) : [],
  };
}

export function getChunkDepthFromPath(hierarchyPath: string): number {
  const parts = splitHierarchyPath(hierarchyPath);
  return Math.max(0, parts.length - 1);
}

export function getChunkDepth(chunk: Pick<Chunk, "depth" | "hierarchy_path">): number {
  if (chunk.hierarchy_path) {
    return getChunkDepthFromPath(chunk.hierarchy_path);
  }

  return chunk.depth ?? 0;
}

export function buildChunkTree(flatChunks: Chunk[]): Chunk[] {
  const roots: Chunk[] = [];
  const byPath = new Map<string, Chunk>();

  const sortedChunks = flatChunks
    .map(normalizeChunk)
    .sort(sortChunks);

  for (const chunk of sortedChunks) {
    const hierarchyPath = chunk.hierarchy_path?.trim();
    if (!hierarchyPath) continue;

    const prefixes = getPathPrefixes(hierarchyPath);
    let parent: Chunk | null = null;

    for (let i = 0; i < prefixes.length; i++) {
      const prefix = prefixes[i];
      const isLeaf = i === prefixes.length - 1;

      let node = byPath.get(prefix);
      if (!node) {
        node = isLeaf
          ? {
              ...chunk,
              children: chunk.children ?? [],
            }
          : createSyntheticChunk(prefix, chunk.start_line, chunk.end_line);
        byPath.set(prefix, node);
      } else if (isLeaf) {
        node.content = chunk.content;
        node.start_line = chunk.start_line;
        node.end_line = chunk.end_line;
        node.depth = getChunkDepth(chunk);
        node.rule_type = chunk.rule_type ?? null;
        node.pattern_used = chunk.pattern_used ?? null;
        node.chunk_type = chunk.chunk_type ?? node.chunk_type;
        node.chunk_index = chunk.chunk_index;
      } else {
        node.start_line = Math.min(node.start_line, chunk.start_line);
        node.end_line = Math.max(node.end_line, chunk.end_line);
      }

      if (parent) {
        attachUniqueChild(parent, node);
      } else if (!roots.some((existing) => existing.hierarchy_path === node.hierarchy_path)) {
        roots.push(node);
      }

      parent = node;
    }
  }

  const sortTree = (nodes: Chunk[]): void => {
    nodes.sort(sortChunks);
    for (const node of nodes) {
      if (node.children?.length) {
        sortTree(node.children);
      }
    }
  };

  sortTree(roots);
  return roots;
}
