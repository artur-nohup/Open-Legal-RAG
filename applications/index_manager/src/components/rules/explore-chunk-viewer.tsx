"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { DocumentChunksResponse, DocumentAnonymisationResponse, DocumentExtractionResponse, DocumentFieldExtractionResponse } from "@/lib/types";
import { ChunkVisualization } from "./chunk-visualization";

type ViewTab = "chunks" | "anonymisation" | "text" | "fields";

interface ExploreChunkViewerProps {
  rowKey: string | null;
  filename: string | null;
}

export function ExploreChunkViewer({
  rowKey,
  filename,
}: ExploreChunkViewerProps) {
  const [activeTab, setActiveTab] = useState<ViewTab>("chunks");
  const [chunks, setChunks] = useState<DocumentChunksResponse | null>(null);
  const [anonymisation, setAnonymisation] = useState<DocumentAnonymisationResponse | null>(null);
  const [extraction, setExtraction] = useState<DocumentExtractionResponse | null>(null);
  const [fieldExtraction, setFieldExtraction] = useState<DocumentFieldExtractionResponse | null>(null);
  const [chunksLoading, setChunksLoading] = useState(false);
  const [anonymisationLoading, setAnonymisationLoading] = useState(false);
  const [extractionLoading, setExtractionLoading] = useState(false);
  const [fieldsLoading, setFieldsLoading] = useState(false);
  const [chunksError, setChunksError] = useState<string | null>(null);
  const [anonymisationError, setAnonymisationError] = useState<string | null>(null);
  const [extractionError, setExtractionError] = useState<string | null>(null);
  const [fieldsError, setFieldsError] = useState<string | null>(null);

  useEffect(() => {
    if (!rowKey) {
      setChunks(null);
      setAnonymisation(null);
      setExtraction(null);
      setFieldExtraction(null);
      setChunksError(null);
      setAnonymisationError(null);
      setExtractionError(null);
      setFieldsError(null);
      return;
    }

    // Fetch all in parallel
    setChunksLoading(true);
    setAnonymisationLoading(true);
    setExtractionLoading(true);
    setFieldsLoading(true);
    setChunksError(null);
    setAnonymisationError(null);
    setExtractionError(null);
    setFieldsError(null);

    fetch(`/api/documents/${encodeURIComponent(rowKey)}/chunks`)
      .then(async (res) => {
        if (res.status === 404) { setChunks(null); return; }
        if (!res.ok) throw new Error("Failed to load chunks");
        setChunks(await res.json());
      })
      .catch((e) => { setChunksError(e.message); setChunks(null); })
      .finally(() => setChunksLoading(false));

    fetch(`/api/documents/${encodeURIComponent(rowKey)}/anonymisation`)
      .then(async (res) => {
        if (res.status === 404) { setAnonymisation(null); return; }
        if (!res.ok) throw new Error("Failed to load anonymisation");
        setAnonymisation(await res.json());
      })
      .catch((e) => { setAnonymisationError(e.message); setAnonymisation(null); })
      .finally(() => setAnonymisationLoading(false));

    fetch(`/api/documents/${encodeURIComponent(rowKey)}/extraction`)
      .then(async (res) => {
        if (res.status === 404) { setExtraction(null); return; }
        if (!res.ok) throw new Error("Failed to load extraction");
        setExtraction(await res.json());
      })
      .catch((e) => { setExtractionError(e.message); setExtraction(null); })
      .finally(() => setExtractionLoading(false));

    fetch(`/api/documents/${encodeURIComponent(rowKey)}/field-extraction`)
      .then(async (res) => {
        if (res.status === 404) { setFieldExtraction(null); return; }
        if (!res.ok) throw new Error("Failed to load field extraction");
        setFieldExtraction(await res.json());
      })
      .catch((e) => { setFieldsError(e.message); setFieldExtraction(null); })
      .finally(() => setFieldsLoading(false));
  }, [rowKey]);

  // Auto-select the tab that has data when document changes
  useEffect(() => {
    if (chunksLoading || anonymisationLoading || extractionLoading || fieldsLoading) return;
    if (fieldExtraction) { setActiveTab("fields"); return; }
    if (anonymisation) { setActiveTab("anonymisation"); return; }
    if (chunks) { setActiveTab("chunks"); return; }
    if (extraction) { setActiveTab("text"); return; }
  }, [chunks, anonymisation, extraction, fieldExtraction, chunksLoading, anonymisationLoading, extractionLoading, fieldsLoading]);

  if (!rowKey) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        Select a document to view its content
      </div>
    );
  }

  const isLoading =
    activeTab === "chunks" ? chunksLoading :
    activeTab === "anonymisation" ? anonymisationLoading :
    activeTab === "text" ? extractionLoading :
    fieldsLoading;
  const hasChunks = !!chunks;
  const hasAnonymisation = !!anonymisation;
  const hasExtraction = !!extraction;
  const hasFields = !!fieldExtraction;

  return (
    <div className="flex h-full flex-col">
      {/* Tab bar */}
      <div className="border-b px-3 py-2 flex items-center gap-3">
        <div className="inline-flex items-center rounded-md bg-muted p-0.5 text-muted-foreground">
          <button
            onClick={() => setActiveTab("chunks")}
            className={`inline-flex items-center gap-1 rounded-sm px-2 py-1 text-xs font-medium transition-colors ${
              activeTab === "chunks"
                ? "bg-background text-foreground shadow-sm"
                : "hover:text-foreground"
            } ${!hasChunks && !chunksLoading ? "opacity-40" : ""}`}
          >
            Chunks
            {hasChunks && (
              <span className="text-[10px] tabular-nums text-muted-foreground">
                {chunks.chunk_count}
              </span>
            )}
          </button>
          <button
            onClick={() => setActiveTab("anonymisation")}
            className={`inline-flex items-center gap-1 rounded-sm px-2 py-1 text-xs font-medium transition-colors ${
              activeTab === "anonymisation"
                ? "bg-background text-foreground shadow-sm"
                : "hover:text-foreground"
            } ${!hasAnonymisation && !anonymisationLoading ? "opacity-40" : ""}`}
          >
            Anon
            {hasAnonymisation && (
              <span className="text-[10px] tabular-nums text-muted-foreground">
                {anonymisation.total_entities_anonymised}
              </span>
            )}
          </button>
          <button
            onClick={() => setActiveTab("text")}
            className={`inline-flex items-center gap-1 rounded-sm px-2 py-1 text-xs font-medium transition-colors ${
              activeTab === "text"
                ? "bg-background text-foreground shadow-sm"
                : "hover:text-foreground"
            } ${!hasExtraction && !extractionLoading ? "opacity-40" : ""}`}
          >
            Text
            {hasExtraction && extraction.content_length > 0 && (
              <span className="text-[10px] tabular-nums text-muted-foreground">
                {extraction.content_length.toLocaleString()}
              </span>
            )}
          </button>
          <button
            onClick={() => setActiveTab("fields")}
            className={`inline-flex items-center gap-1 rounded-sm px-2 py-1 text-xs font-medium transition-colors ${
              activeTab === "fields"
                ? "bg-background text-foreground shadow-sm"
                : "hover:text-foreground"
            } ${!hasFields && !fieldsLoading ? "opacity-40" : ""}`}
          >
            Fields
            {hasFields && (
              <span className="text-[10px] tabular-nums text-muted-foreground">
                {Object.keys(fieldExtraction.fields).length}
              </span>
            )}
          </button>
        </div>
        <span className="text-xs text-muted-foreground truncate">
          {filename || rowKey}
        </span>
      </div>

      {/* Content */}
      <div className="flex-1 min-h-0">
        {isLoading ? (
          <div className="p-3 space-y-2">
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-3/4" />
            <Skeleton className="h-4 w-5/6" />
          </div>
        ) : activeTab === "chunks" ? (
          <ChunksView chunks={chunks} extractedText={extraction?.extracted_text ?? null} error={chunksError} />
        ) : activeTab === "anonymisation" ? (
          <AnonymisationView anonymisation={anonymisation} error={anonymisationError} />
        ) : activeTab === "text" ? (
          <ExtractionView extraction={extraction} error={extractionError} />
        ) : (
          <FieldExtractionView fieldExtraction={fieldExtraction} error={fieldsError} />
        )}
      </div>
    </div>
  );
}

function ChunksView({
  chunks,
  extractedText,
  error,
}: {
  chunks: DocumentChunksResponse | null;
  extractedText: string | null;
  error: string | null;
}) {
  if (error) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {error}
      </div>
    );
  }
  if (!chunks) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        No chunks available for this document.
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      <div className="px-3 py-2 border-b flex items-center gap-2">
        <Badge variant="outline" className="text-[10px]">
          {chunks.chunking_mode}
        </Badge>
        <span className="text-[10px] tabular-nums text-muted-foreground">
          {chunks.chunk_count} chunks
        </span>
        {chunks.completed_at && (
          <span className="text-[10px] text-muted-foreground">
            {new Date(chunks.completed_at).toLocaleString()}
          </span>
        )}
      </div>
      <div className="flex-1 min-h-0">
        <ChunkVisualization chunks={chunks.chunks} extractedText={extractedText} />
      </div>
    </div>
  );
}

function AnonymisationView({
  anonymisation,
  error,
}: {
  anonymisation: DocumentAnonymisationResponse | null;
  error: string | null;
}) {
  if (error) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {error}
      </div>
    );
  }
  if (!anonymisation) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        No anonymisation output available for this document.
      </div>
    );
  }

  const entityEntries = Object.entries(anonymisation.entity_summary);
  const cipherEntries = Object.entries(anonymisation.cipher_map);

  return (
    <ScrollArea className="h-full">
      <div className="px-3 py-2 border-b flex items-center gap-2 flex-wrap">
        <Badge variant="outline" className="text-[10px]">
          v{anonymisation.processing_version}
        </Badge>
        <Badge variant="outline" className="text-[10px]">
          {anonymisation.model}
        </Badge>
        <span className="text-[10px] text-muted-foreground">
          {anonymisation.total_entities_anonymised} entities ({anonymisation.regex_entities_removed} regex, {anonymisation.llm_entities_extracted} LLM)
        </span>
        <span className="text-[10px] text-muted-foreground">
          {anonymisation.processed_chunk_count}/{anonymisation.total_chunk_count} chunks
        </span>
        <span className="text-[10px] text-muted-foreground">
          {(anonymisation.total_prompt_tokens + anonymisation.total_completion_tokens).toLocaleString()} tokens
        </span>
        {anonymisation.completed_at && (
          <span className="text-[10px] text-muted-foreground">
            {new Date(anonymisation.completed_at).toLocaleString()}
          </span>
        )}
      </div>

      {/* Entity summary */}
      {entityEntries.length > 0 && (
        <div className="px-3 py-2 border-b">
          <div className="text-[10px] font-medium text-muted-foreground mb-1">Entity Summary</div>
          <div className="flex flex-wrap gap-1">
            {entityEntries.map(([type, count]) => (
              <Badge key={type} variant="secondary" className="text-[10px] px-1.5 py-0">
                {type}: {count}
              </Badge>
            ))}
          </div>
        </div>
      )}

      {/* Cipher map */}
      {cipherEntries.length > 0 && (
        <div className="px-3 py-2 border-b">
          <div className="text-[10px] font-medium text-muted-foreground mb-1">Cipher Map</div>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="text-[10px] h-6">Cipher</TableHead>
                <TableHead className="text-[10px] h-6">Original Values</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {cipherEntries.map(([cipher, texts]) => (
                <TableRow key={cipher}>
                  <TableCell className="text-[10px] font-mono font-medium py-1">
                    {cipher}
                  </TableCell>
                  <TableCell className="text-[10px] py-1">
                    {texts.join(", ")}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      {/* Anonymised chunks */}
      <div className="px-3 py-2">
        <div className="text-[10px] font-medium text-muted-foreground mb-1">Anonymised Chunks</div>
        <pre className="text-xs font-mono whitespace-pre-wrap break-words">
          {JSON.stringify(anonymisation.anonymised_chunks, null, 2)}
        </pre>
      </div>
    </ScrollArea>
  );
}

function ExtractionView({
  extraction,
  error,
}: {
  extraction: DocumentExtractionResponse | null;
  error: string | null;
}) {
  if (error) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {error}
      </div>
    );
  }
  if (!extraction) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        No extracted text available for this document.
      </div>
    );
  }

  return (
    <ScrollArea className="h-full">
      <div className="px-3 py-2 border-b flex items-center gap-2">
        <Badge variant="outline" className="text-[10px]">
          {extraction.extractor_version}
        </Badge>
        <span className="text-[10px] text-muted-foreground">
          {extraction.content_length.toLocaleString()} chars
        </span>
        {extraction.completed_at && (
          <span className="text-[10px] text-muted-foreground">
            {new Date(extraction.completed_at).toLocaleString()}
          </span>
        )}
      </div>
      <pre className="p-3 text-xs font-mono whitespace-pre-wrap break-words">
        {extraction.extracted_text}
      </pre>
    </ScrollArea>
  );
}

function FieldExtractionView({
  fieldExtraction,
  error,
}: {
  fieldExtraction: DocumentFieldExtractionResponse | null;
  error: string | null;
}) {
  if (error) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {error}
      </div>
    );
  }
  if (!fieldExtraction) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        No field extraction data available for this document.
      </div>
    );
  }

  const fields = Object.entries(fieldExtraction.fields);

  return (
    <ScrollArea className="h-full">
      {fieldExtraction.stopped && (
        <div className="mx-3 mt-2 rounded-md bg-destructive/10 border border-destructive/30 px-3 py-2">
          <div className="flex items-center gap-2">
            <Badge variant="destructive" className="text-[10px]">
              Stopped
            </Badge>
            <span className="text-xs font-medium text-destructive">
              Processing stopped early
            </span>
          </div>
          <p className="text-xs text-destructive/80 mt-1">
            Field <span className="font-mono font-medium">{fieldExtraction.stop_field}</span> matched
            stop value <span className="font-mono font-medium">{fieldExtraction.stop_value}</span>
          </p>
        </div>
      )}

      <div className="px-3 py-2 border-b flex items-center gap-2">
        <Badge variant="outline" className="text-[10px]">
          {fieldExtraction.model}
        </Badge>
        <span className="text-[10px] text-muted-foreground">
          {fieldExtraction.input_chars.toLocaleString()} chars input
        </span>
        <span className="text-[10px] text-muted-foreground">
          {fieldExtraction.prompt_tokens + fieldExtraction.completion_tokens} tokens
        </span>
        {fieldExtraction.completed_at && (
          <span className="text-[10px] text-muted-foreground">
            {new Date(fieldExtraction.completed_at).toLocaleString()}
          </span>
        )}
      </div>

      <div className="p-3">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="text-xs h-8">Field</TableHead>
              <TableHead className="text-xs h-8">Value</TableHead>
              <TableHead className="text-xs h-8">Type</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {fields.length === 0 ? (
              <TableRow>
                <TableCell colSpan={3} className="text-center text-xs text-muted-foreground">
                  No fields extracted.
                </TableCell>
              </TableRow>
            ) : (
              fields.map(([name, value]) => (
                <TableRow key={name}>
                  <TableCell className="text-xs font-mono font-medium py-1.5">
                    {name}
                  </TableCell>
                  <TableCell className="text-xs py-1.5">
                    {value === null ? (
                      <span className="text-muted-foreground italic">null</span>
                    ) : typeof value === "object" ? (
                      <pre className="text-[10px] font-mono whitespace-pre-wrap">
                        {JSON.stringify(value, null, 2)}
                      </pre>
                    ) : (
                      String(value)
                    )}
                  </TableCell>
                  <TableCell className="text-xs text-muted-foreground py-1.5">
                    {value === null ? "null" : typeof value}
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </div>
    </ScrollArea>
  );
}
