"use client";

import { useState, useCallback, useRef, useEffect } from "react";
import { SearchBar } from "@/components/search-bar";
import { SearchResults } from "@/components/search-results";
import { ChunkViewer } from "@/components/chunk-viewer";
import { HierarchyTreePanel } from "@/components/hierarchy-tree-panel";
import {
  ResizablePanelGroup,
  ResizablePanel,
  ResizableHandle,
} from "@/components/ui/resizable";
import { search, getDocument } from "@/lib/search-client";
import { getChunkNavigation } from "@/lib/chunk-utils";
import {
  type FilterConfig,
  type ActiveFilters,
  type FilterValue,
  type FacetResults,
} from "@/lib/filter-types";
import type { IndexInfo } from "@/components/index-selector";
import type {
  SearchResult,
  ChunkNavigation,
  ChunkerDocument,
} from "@/lib/types";

function getDownloadFileName(title: string, kind: "original" | "chunk_export" = "chunk_export") {
  const sanitizedTitle = title
    .trim()
    .replace(/[^a-zA-Z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");

  const base = sanitizedTitle || "document";
  return kind === "original" ? `${base}.txt` : `${base}_chunk_export.txt`;
}

export default function Home() {
  const MIN_RESULTS_PANE_WIDTH = 340;
  const MIN_TREE_PANE_WIDTH = 260;

  // Index state
  const [indices, setIndices] = useState<IndexInfo[]>([]);
  const [indicesLoading, setIndicesLoading] = useState(true);
  const [selectedIndex, setSelectedIndex] = useState<string | null>(null);

  // Filter state
  const [filterConfigs, setFilterConfigs] = useState<FilterConfig[]>([]);
  const [activeFilters, setActiveFilters] = useState<ActiveFilters>({});
  const [facets, setFacets] = useState<FacetResults>({});
  const [filtersOpen, setFiltersOpen] = useState(false);

  // Search state
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [navigation, setNavigation] = useState<ChunkNavigation | null>(null);
  const [hasSearched, setHasSearched] = useState(false);
  const [revealedTreeState, setRevealedTreeState] = useState<{
    docId: string | null;
    paths: string[];
  }>({
    docId: null,
    paths: [],
  });

  const searchInputRef = useRef<HTMLInputElement>(null);
  const documentCacheRef = useRef<Record<string, ChunkerDocument>>({});
  const searchSeqRef = useRef(0);
  const selectedIndexRef = useRef<string | null>(null);
  selectedIndexRef.current = selectedIndex;

  // Stable refs for keyboard handler
  const navigationRef = useRef(navigation);
  navigationRef.current = navigation;
  const resultsRef = useRef(results);
  resultsRef.current = results;
  const selectedIdRef = useRef(selectedId);
  selectedIdRef.current = selectedId;

  const getDocumentCacheKey = useCallback((docId: string, indexName: string) => {
    return `${indexName}:${docId}`;
  }, []);

  const getCachedDocument = useCallback(
    async (docId: string, indexName: string) => {
      const cacheKey = getDocumentCacheKey(docId, indexName);
      let doc = documentCacheRef.current[cacheKey];
      if (!doc) {
        doc = await getDocument(docId, indexName);
        documentCacheRef.current[cacheKey] = doc;
      }
      return doc;
    },
    [getDocumentCacheKey]
  );

  // -----------------------------------------------------------------------
  // Fetch indices on mount
  // -----------------------------------------------------------------------
  useEffect(() => {
    let cancelled = false;
    async function fetchIndices() {
      try {
        const res = await fetch("/api/search/indices");
        if (!res.ok) throw new Error(`${res.status}`);
        const data = await res.json();
        if (cancelled) return;

        const list = data.indices as IndexInfo[];
        setIndices(list);

        // Pre-select: env default if it exists, else first
        const defaultName = process.env.NEXT_PUBLIC_ES_INDEX_NAME;
        const match = list.find((i) => i.name === defaultName);
        const initial = match ?? list[0];
        if (initial) {
          setSelectedIndex(initial.name);
        }
      } catch (err) {
        console.error("Failed to fetch indices:", err);
      } finally {
        if (!cancelled) setIndicesLoading(false);
      }
    }
    fetchIndices();
    return () => { cancelled = true; };
  }, []);

  // -----------------------------------------------------------------------
  // Fetch mapping when index changes, then prefetch facets
  // -----------------------------------------------------------------------
  useEffect(() => {
    if (!selectedIndex) return;

    let cancelled = false;
    async function fetchMappingAndFacets() {
      try {
        const res = await fetch(
          `/api/search/indices/${encodeURIComponent(selectedIndex!)}/mapping`
        );
        if (!res.ok) throw new Error(`${res.status}`);
        const data = await res.json();
        if (cancelled) return;

        const configs = data.filters as FilterConfig[];
        setFilterConfigs(configs);
        setActiveFilters({});

        // Prefetch facets with a size-0 search so filters show values immediately
        const facetFields = configs
          .filter((f) => f.type === "checkbox-list" || f.type === "searchable-list")
          .map((f) => f.field);

        if (facetFields.length > 0) {
          const facetRes = await fetch("/api/search", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              query: "*",
              size: 0,
              index: selectedIndex,
              facetFields,
            }),
          });
          if (facetRes.ok && !cancelled) {
            const facetData = await facetRes.json();
            setFacets(facetData.facets ?? {});
          }
        } else {
          setFacets({});
        }
      } catch (err) {
        console.error("Failed to fetch mapping:", err);
        if (!cancelled) {
          setFilterConfigs([]);
          setFacets({});
        }
      }
    }
    fetchMappingAndFacets();
    return () => { cancelled = true; };
  }, [selectedIndex]);

  // -----------------------------------------------------------------------
  // Handle index change
  // -----------------------------------------------------------------------
  const handleIndexChange = useCallback((name: string) => {
    setSelectedIndex(name);
    setResults([]);
    setTotalCount(0);
    setHasSearched(false);
    setSelectedId(null);
    setNavigation(null);
    setRevealedTreeState({ docId: null, paths: [] });
  }, []);

  const updateRevealedPaths = useCallback((docId: string, path: string) => {
    setRevealedTreeState((previous) => {
      if (previous.docId !== docId) {
        return { docId, paths: [path] };
      }
      if (previous.paths.includes(path)) {
        return previous;
      }
      return { docId, paths: [...previous.paths, path] };
    });
  }, []);

  // Select a result and load its document tree
  const selectResult = useCallback(
    async (result: SearchResult, indexName?: string) => {
      const resolvedIndex = indexName ?? selectedIndexRef.current;
      if (!resolvedIndex) return;

      setSelectedId(result.chunk.id);

      try {
        const doc = await getCachedDocument(result.chunk.doc_id, resolvedIndex);

        const nav = getChunkNavigation(
          doc,
          result.chunk.hierarchy_path,
          result.chunk.document_title,
          resolvedIndex
        );
        if (!nav) {
          setNavigation(null);
          return;
        }

        setNavigation(nav);
        updateRevealedPaths(result.chunk.doc_id, result.chunk.hierarchy_path);
      } catch (err) {
        console.error("Failed to load document:", err);
      }
    },
    [getCachedDocument, updateRevealedPaths]
  );

  // -----------------------------------------------------------------------
  // Search
  // -----------------------------------------------------------------------
  const performSearch = useCallback(
    async (searchQuery: string, filtersOverride?: ActiveFilters) => {
      const seq = ++searchSeqRef.current;
      const filtersToSend = filtersOverride ?? activeFilters;

      // Build filters to send: only include non-empty
      const cleanFilters: ActiveFilters = {};
      for (const [k, v] of Object.entries(filtersToSend)) {
        if (v === undefined || v === null) continue;
        if (Array.isArray(v) && v.length === 0) continue;
        cleanFilters[k] = v;
      }

      const hasFilters = Object.keys(cleanFilters).length > 0;

      // Collect keyword fields for faceting (checkbox-list and searchable-list)
      const facetFields = filterConfigs
        .filter((f) => f.type === "checkbox-list" || f.type === "searchable-list")
        .map((f) => f.field);

      try {
        const response = await search(
          searchQuery || "*",
          50,
          selectedIndex ?? undefined,
          hasFilters ? cleanFilters : undefined,
          facetFields.length > 0 ? facetFields : undefined
        );

        if (seq !== searchSeqRef.current) return;

        setResults(response.results);
        setTotalCount(response.totalCount);
        setFacets(response.facets);
        setHasSearched(true);

        if (response.results.length > 0) {
          void selectResult(response.results[0], selectedIndex ?? undefined);
        } else {
          setSelectedId(null);
          setNavigation(null);
        }
      } catch (err) {
        console.error("Search failed:", err);
        if (seq === searchSeqRef.current) {
          setResults([]);
          setTotalCount(0);
        }
      }
    },
    [selectResult, selectedIndex, activeFilters, filterConfigs]
  );

  const handleSearch = useCallback(() => {
    setRevealedTreeState({ docId: null, paths: [] });
    performSearch(query);
  }, [query, performSearch]);

  const handleQueryChange = useCallback(
    (newQuery: string) => {
      setQuery(newQuery);
      if (newQuery.trim()) {
        performSearch(newQuery);
      } else {
        setResults([]);
        setTotalCount(0);
        setHasSearched(false);
        setSelectedId(null);
        setNavigation(null);
        setRevealedTreeState({ docId: null, paths: [] });
      }
    },
    [performSearch]
  );

  const handleFilterChange = useCallback(
    (field: string, value: FilterValue | undefined) => {
      setActiveFilters((prev) => {
        const next = { ...prev };
        if (value === undefined) {
          delete next[field];
        } else {
          next[field] = value;
        }
        // Re-trigger search with updated filters
        performSearch(query || "*", next);
        return next;
      });
    },
    [performSearch, query]
  );

  const handleClearFilters = useCallback(() => {
    setActiveFilters({});
    performSearch(query || "*", {});
  }, [performSearch, query]);

  const handleSelect = useCallback(
    async (result: SearchResult) => {
      await selectResult(result, selectedIndex ?? undefined);
    },
    [selectResult, selectedIndex]
  );

  const downloadDocumentById = useCallback(
    async (docId: string, fallbackTitle?: string) => {
      const indexName = navigation?.indexName ?? selectedIndexRef.current;
      if (!indexName) return;

      try {
        const doc = await getCachedDocument(docId, indexName);

        const documentTitle = fallbackTitle ?? docId;
        const hasOriginalText = Boolean(doc.original_text && doc.original_text.trim());
        const content = hasOriginalText
          ? (doc.original_text as string)
          : [...doc.chunks]
              .sort((a, b) => {
                if (a.chunk_index !== undefined && b.chunk_index !== undefined) {
                  return a.chunk_index - b.chunk_index;
                }
                if (a.start_line !== b.start_line) {
                  return a.start_line - b.start_line;
                }
                return a.hierarchy_path.localeCompare(b.hierarchy_path, undefined, {
                  numeric: true,
                });
              })
              .map((chunk) => chunk.content)
              .filter((value) => value.length > 0)
              .join("\n\n");

        const blob = new Blob([content], {
          type: "text/plain;charset=utf-8",
        });
        const url = window.URL.createObjectURL(blob);
        const link = window.document.createElement("a");

        link.href = url;
        link.download = getDownloadFileName(
          documentTitle,
          hasOriginalText ? "original" : "chunk_export"
        );
        window.document.body.appendChild(link);
        link.click();
        link.remove();
        window.URL.revokeObjectURL(url);
      } catch (err) {
        console.error("Failed to download document:", err);
      }
    },
    [getCachedDocument, navigation]
  );

  const handleDownloadOriginalDocument = useCallback(
    (result: SearchResult) => {
      downloadDocumentById(result.chunk.doc_id, result.chunk.document_title);
    },
    [downloadDocumentById]
  );

  const handleNavigate = useCallback(
    async (hierarchyPath: string) => {
      if (!navigation) return;

      try {
        const doc = await getCachedDocument(
          navigation.docId,
          navigation.indexName
        );

        const title = navigation.documentTitle;
        const nav = getChunkNavigation(
          doc,
          hierarchyPath,
          title,
          navigation.indexName
        );
        if (nav) {
          setNavigation(nav);
          updateRevealedPaths(navigation.docId, hierarchyPath);
          setSelectedId(null);
        }
      } catch (err) {
        console.error("Failed to navigate:", err);
      }
    },
    [getCachedDocument, navigation, updateRevealedPaths]
  );

  // Stable refs for keyboard handler
  const handleNavigateRef = useRef(handleNavigate);
  handleNavigateRef.current = handleNavigate;
  const handleSelectRef = useRef(handleSelect);
  handleSelectRef.current = handleSelect;

  // Keyboard navigation
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      const inInput =
        tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";

      // Shift+Arrow → switch between search results (works from search input too)
      const currentResults = resultsRef.current;
      if (
        currentResults.length > 0 &&
        e.shiftKey &&
        !e.metaKey &&
        !e.ctrlKey &&
        !e.altKey &&
        (e.key === "ArrowUp" || e.key === "ArrowDown")
      ) {
        e.preventDefault();
        if (inInput) (e.target as HTMLElement).blur();

        const currentId = selectedIdRef.current;
        const idx = currentResults.findIndex((r) => r.chunk.id === currentId);

        let nextIdx: number;
        if (e.key === "ArrowUp") {
          nextIdx = idx <= 0 ? currentResults.length - 1 : idx - 1;
        } else {
          nextIdx = idx >= currentResults.length - 1 ? 0 : idx + 1;
        }

        handleSelectRef.current(currentResults[nextIdx]);
        return;
      }

      // Don't intercept other keys when typing in inputs
      if (inInput) return;

      const nav = navigationRef.current;

      // Arrow keys → tree navigation (only when a document is open)
      if (nav && !e.shiftKey && !e.metaKey && !e.ctrlKey && !e.altKey) {
        switch (e.key) {
          case "ArrowLeft":
            if (nav.parent) {
              e.preventDefault();
              handleNavigateRef.current(nav.parent.hierarchy_path);
            }
            return;
          case "ArrowRight":
            if (nav.current.children[0]) {
              e.preventDefault();
              handleNavigateRef.current(
                nav.current.children[0].hierarchy_path
              );
            }
            return;
          case "ArrowUp":
            if (nav.previousSibling) {
              e.preventDefault();
              handleNavigateRef.current(nav.previousSibling.hierarchy_path);
            }
            return;
          case "ArrowDown":
            if (nav.nextSibling) {
              e.preventDefault();
              handleNavigateRef.current(nav.nextSibling.hierarchy_path);
            }
            return;
        }
      }

      // Printable character → focus search bar
      if (
        e.key.length === 1 &&
        !e.metaKey &&
        !e.ctrlKey &&
        !e.altKey
      ) {
        searchInputRef.current?.focus();
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  return (
    <div className="h-screen flex flex-col overflow-hidden">
      {/* Header */}
      <header className="border-b bg-card shrink-0">
        <div className="max-w-[1600px] mx-auto px-6 py-4">
          <div className="flex items-center gap-4 mb-4">
            <div
              className="h-8 w-8 rounded-md bg-primary flex items-center justify-center"
              aria-hidden
            >
              <span className="text-primary-foreground font-bold text-sm">
                R
              </span>
            </div>
            <div>
              <h1 className="text-lg font-semibold">Legal Document Search</h1>
              <p className="text-xs text-muted-foreground">
                Hierarchical document chunk search
              </p>
            </div>
          </div>
          <SearchBar
            ref={searchInputRef}
            query={query}
            onQueryChange={handleQueryChange}
            onSearch={handleSearch}
            resultCount={results.length}
            totalCount={totalCount}
            filters={filterConfigs}
            facets={facets}
            activeFilters={activeFilters}
            onFilterChange={handleFilterChange}
            onClearFilters={handleClearFilters}
            filtersOpen={filtersOpen}
            onFiltersOpenChange={setFiltersOpen}
            indices={indices}
            selectedIndex={selectedIndex}
            onIndexChange={handleIndexChange}
            indicesLoading={indicesLoading}
          />
        </div>
      </header>

      {/* Main content */}
      <main className="flex-1 min-h-0 overflow-hidden">
        {!hasSearched ? (
          <div className="h-full flex flex-col items-center justify-center text-muted-foreground px-6">
            <div className="h-16 w-16 rounded-full bg-primary/10 flex items-center justify-center mb-4">
              <span className="text-primary text-2xl font-bold">?</span>
            </div>
            <p className="text-lg font-medium">Search NDA clauses</p>
            <p className="text-sm mt-1 text-center max-w-md">
              Search across chunked legal documents. Try &quot;confidential
              information&quot;, &quot;liability&quot;, &quot;governing
              law&quot;, or &quot;penalty&quot;.
            </p>
          </div>
        ) : navigation ? (
          <ResizablePanelGroup orientation="horizontal" className="h-full">
            <ResizablePanel defaultSize="24%" minSize="10%" maxSize="55%">
              <div
                className="h-full w-full min-w-0 p-2 overflow-hidden"
                style={{ minWidth: `${MIN_RESULTS_PANE_WIDTH}px` }}
              >
                <SearchResults
                  results={results}
                  selectedId={selectedId}
                  onSelect={handleSelect}
                  onDownloadOriginalDocument={handleDownloadOriginalDocument}
                />
              </div>
            </ResizablePanel>

            <ResizableHandle withHandle />

            <ResizablePanel defaultSize="52%" minSize="20%">
              <div className="h-full min-w-0 p-3">
                <ChunkViewer
                  navigation={navigation}
                  onNavigate={handleNavigate}
                  onDownloadOriginalDocument={() =>
                    downloadDocumentById(
                      navigation.docId,
                      navigation.documentTitle
                    )
                  }
                />
              </div>
            </ResizablePanel>

            <ResizableHandle withHandle />

            <ResizablePanel defaultSize="24%" minSize="14%" maxSize="45%">
              <div
                className="h-full w-full min-w-0 p-3 overflow-hidden"
                style={{ minWidth: `${MIN_TREE_PANE_WIDTH}px` }}
              >
                <HierarchyTreePanel
                  navigation={navigation}
                  revealedPaths={
                    revealedTreeState.docId === navigation.docId
                      ? revealedTreeState.paths
                      : []
                  }
                  onNavigate={handleNavigate}
                />
              </div>
            </ResizablePanel>
          </ResizablePanelGroup>
        ) : (
          <div className="h-full max-w-2xl mx-auto p-4 overflow-y-auto">
            <SearchResults
              results={results}
              selectedId={selectedId}
              onSelect={handleSelect}
              onDownloadOriginalDocument={handleDownloadOriginalDocument}
            />
          </div>
        )}
      </main>
    </div>
  );
}
