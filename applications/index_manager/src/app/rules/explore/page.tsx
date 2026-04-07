"use client";

import { useCallback, useState } from "react";
import {
  ResizablePanelGroup,
  ResizablePanel,
  ResizableHandle,
} from "@/components/ui/resizable";
import { ExploreRuleList } from "@/components/rules/explore-rule-list";
import { ExploreDocumentTable } from "@/components/rules/explore-document-table";
import { ExploreChunkViewer } from "@/components/rules/explore-chunk-viewer";

export default function ExploreRulesPage() {
  const [selectedRuleId, setSelectedRuleId] = useState<string | null>(null);
  const [selectedRowKey, setSelectedRowKey] = useState<string | null>(null);
  const [selectedFilename, setSelectedFilename] = useState<string | null>(null);

  const handleSelectRule = useCallback((ruleId: string | null) => {
    setSelectedRuleId(ruleId);
    setSelectedRowKey(null);
    setSelectedFilename(null);
  }, []);

  const handleSelectRow = useCallback((rowKey: string, filename: string | null) => {
    setSelectedRowKey(rowKey);
    setSelectedFilename(filename);
  }, []);

  return (
    <div className="-m-6 h-[calc(100vh-3.5rem)]">
      <ResizablePanelGroup orientation="horizontal">
        <ResizablePanel defaultSize={20} minSize={12}>
          <ExploreRuleList
            selectedRuleId={selectedRuleId}
            onSelectRule={handleSelectRule}
          />
        </ResizablePanel>
        <ResizableHandle withHandle />
        <ResizablePanel defaultSize={45} minSize={20}>
          <ExploreDocumentTable
            ruleId={selectedRuleId}
            selectedRowKey={selectedRowKey}
            onSelectRow={handleSelectRow}
          />
        </ResizablePanel>
        <ResizableHandle withHandle />
        <ResizablePanel defaultSize={35} minSize={15}>
          <ExploreChunkViewer
            rowKey={selectedRowKey}
            filename={selectedFilename}
          />
        </ResizablePanel>
      </ResizablePanelGroup>
    </div>
  );
}
