"use client";

import { ScrollArea } from "@/components/ui/scroll-area";
import { ChunkCard } from "@/components/chunk-card";
import { SearchResult } from "@/lib/types";

interface SearchResultsProps {
  results: SearchResult[];
  selectedId: string | null;
  onSelect: (result: SearchResult) => void;
  onDownloadOriginalDocument: (result: SearchResult) => void;
}

export function SearchResults({
  results,
  selectedId,
  onSelect,
  onDownloadOriginalDocument,
}: SearchResultsProps) {
  if (results.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center h-full text-muted-foreground py-20">
        <p className="text-lg font-medium">No results</p>
        <p className="text-sm mt-1">
          Try searching for terms like &quot;confidential&quot;, &quot;liability&quot;, or
          &quot;governing law&quot;
        </p>
      </div>
    );
  }

  return (
    <ScrollArea className="h-full w-full min-w-0">
      <div className="w-full min-w-0 space-y-3 pr-1">
        {results.map((result) => (
          <ChunkCard
            key={result.chunk.id}
            result={result}
            isSelected={selectedId === result.chunk.id}
            onClick={() => onSelect(result)}
            onDownloadOriginalDocument={() => onDownloadOriginalDocument(result)}
          />
        ))}
      </div>
    </ScrollArea>
  );
}
