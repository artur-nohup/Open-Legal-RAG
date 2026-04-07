// Matches agentic_chunker SkillResponseData.chunks[] shape
export interface ChunkOutput {
  content: string;
  start_line: number;
  end_line: number;
  depth: number;
  hierarchy_path: string;
  rule_type?: string | null;
  pattern_used?: string | null;
  chunk_type: string | null;
  heading_line_count?: number;
  chunk_index?: number;
  is_synthetic?: boolean;
  content_source?: "stored" | "reconstructed" | "missing";
}

// Flat chunk document (future input contract from chunker app)
export interface ChunkerDocument {
  doc_id: string;
  index_name?: string;
  total_chunks: number;
  chunks: ChunkOutput[];
  original_text?: string;
  source_sample?: string;
}

// Tree node used only in UI navigation (rebuilt from flat chunks)
export interface NavigationNode extends ChunkOutput {
  children: NavigationNode[];
}

// A flat chunk as stored in Elasticsearch
export interface IndexedChunk {
  id: string;
  doc_id: string;
  content: string;
  start_line: number;
  end_line: number;
  depth: number;
  hierarchy_path: string;
  chunk_type: string | null;
  document_title: string;
  breadcrumb?: string[];
  content_with_context?: string;
  chunk_index?: number;
  heading_line_count?: number;
  // Metadata fields
  dossier_name?: string;
  dossier_id?: string;
  extension?: string;
  document_language?: string;
  filename?: string;
  create_date?: string;
  modify_date?: string;
  blob_path?: string;
}

// A search result
export interface SearchResult {
  chunk: IndexedChunk;
  score: number;
  highlights: string[];
}

// For the chunk viewer: a resolved chunk with navigation context
export interface ChunkNavigation {
  current: NavigationNode;
  parent: NavigationNode | null;
  previousSibling: NavigationNode | null;
  nextSibling: NavigationNode | null;
  breadcrumb: NavigationNode[]; // root -> ... -> current
  documentTitle: string;
  docId: string;
  indexName: string;
}

// A single facet value with its count
export interface FacetValue {
  value: string;
  label?: string;
  count: number;
}
