"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  useReactTable,
  getCoreRowModel,
  flexRender,
  type PaginationState,
  type SortingState,
  type ColumnDef,
} from "@tanstack/react-table";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { RuleSqlViewer } from "./rule-sql-viewer";
import {
  ChevronLeft,
  ChevronRight,
  ChevronsLeft,
  ChevronsRight,
  ArrowUpDown,
  ArrowUp,
  ArrowDown,
} from "lucide-react";
import type { DocumentRow, DocumentListResponse, Rule } from "@/lib/types";

interface ExploreDocumentTableProps {
  ruleId: string | null;
  selectedRowKey: string | null;
  onSelectRow: (rowKey: string, filename: string | null) => void;
}

const columns: ColumnDef<DocumentRow>[] = [
  {
    accessorKey: "filename",
    header: "Filename",
    cell: ({ row }) => (
      <span className="max-w-[200px] truncate font-medium block">
        {row.getValue("filename") || "\u2014"}
      </span>
    ),
  },
  {
    accessorKey: "extension",
    header: "Ext",
    cell: ({ row }) => (
      <span className="text-muted-foreground">
        {row.getValue("extension") || "\u2014"}
      </span>
    ),
  },
  {
    id: "pipeline",
    header: "Pipeline",
    enableSorting: false,
    cell: ({ row }) => {
      const doc = row.original as DocumentRow & {
        extraction_should?: boolean;
        extraction_done?: boolean;
        field_extraction_should?: boolean;
        field_extraction_done?: boolean;
        field_extraction_stopped?: boolean;
        chunking_should?: boolean;
        chunking_done?: boolean;
        embedding_should?: boolean;
        embedding_done?: boolean;
      };
      return (
        <div className="flex gap-1">
          {doc.extraction_should && (
            <Badge
              variant={doc.extraction_done ? "default" : "secondary"}
              className="text-[10px] px-1 py-0"
            >
              E{doc.extraction_done ? "\u2713" : ""}
            </Badge>
          )}
          {doc.field_extraction_should && (
            <>
              <Badge
                variant={doc.field_extraction_done ? "default" : "secondary"}
                className="text-[10px] px-1 py-0"
              >
                F{doc.field_extraction_done ? "\u2713" : ""}
              </Badge>
              {doc.field_extraction_stopped && (
                <Badge
                  variant="destructive"
                  className="text-[10px] px-1 py-0"
                >
                  Stopped
                </Badge>
              )}
            </>
          )}
          {doc.chunking_should && (
            <Badge
              variant={doc.chunking_done ? "default" : "secondary"}
              className="text-[10px] px-1 py-0"
            >
              C{doc.chunking_done ? "\u2713" : ""}
            </Badge>
          )}
          {doc.embedding_should && (
            <Badge
              variant={doc.embedding_done ? "default" : "secondary"}
              className="text-[10px] px-1 py-0"
            >
              Em{doc.embedding_done ? "\u2713" : ""}
            </Badge>
          )}
        </div>
      );
    },
  },
];

export function ExploreDocumentTable({
  ruleId,
  selectedRowKey,
  onSelectRow,
}: ExploreDocumentTableProps) {
  const ROW_HEIGHT = 33; // px per table row (py-1.5 + text-xs + border)
  const HEADER_HEIGHT = 33; // table header row

  const scrollRef = useRef<HTMLDivElement>(null);
  const [data, setData] = useState<DocumentRow[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [selectedRule, setSelectedRule] = useState<Rule | null>(null);
  const [ruleLoading, setRuleLoading] = useState(false);
  const [pagination, setPagination] = useState<PaginationState>({
    pageIndex: 0,
    pageSize: 50,
  });

  // Dynamically compute pageSize based on available scroll area height
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;

    const compute = () => {
      const available = el.clientHeight - HEADER_HEIGHT;
      const rows = Math.max(10, Math.floor(available / ROW_HEIGHT));
      setPagination((prev) =>
        prev.pageSize === rows ? prev : { ...prev, pageSize: rows }
      );
    };

    compute();
    const observer = new ResizeObserver(compute);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const [sorting, setSorting] = useState<SortingState>([]);

  // Search
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search), 300);
    return () => clearTimeout(timer);
  }, [search]);

  // Reset state when rule changes
  useEffect(() => {
    setSearch("");
    setDebouncedSearch("");
    setPagination((prev) => ({ ...prev, pageIndex: 0 }));
    setSorting([]);
  }, [ruleId]);

  useEffect(() => {
    if (!ruleId) {
      setSelectedRule(null);
      setRuleLoading(false);
      return;
    }

    const controller = new AbortController();
    setRuleLoading(true);
    setSelectedRule(null);

    fetch(`/api/rules/${ruleId}`, { signal: controller.signal })
      .then((res) => res.json())
      .then((json) => {
        if (!controller.signal.aborted) {
          setSelectedRule(
            json && typeof json === "object" && !Array.isArray(json)
              ? (json as Rule)
              : null
          );
        }
      })
      .catch((error) => {
        if ((error as Error).name !== "AbortError") {
          console.error(error);
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setRuleLoading(false);
        }
      });

    return () => controller.abort();
  }, [ruleId]);

  const fetchData = useCallback(async () => {
    if (!ruleId) return;
    setLoading(true);
    const params = new URLSearchParams();
    params.set("page", String(pagination.pageIndex + 1));
    params.set("pageSize", String(pagination.pageSize));

    if (sorting.length > 0) {
      params.set("sortField", sorting[0].id);
      params.set("sortDirection", sorting[0].desc ? "desc" : "asc");
    }
    if (debouncedSearch) params.set("search", debouncedSearch);

    try {
      const res = await fetch(`/api/rules/${ruleId}/documents?${params}`);
      const json: DocumentListResponse = await res.json();
      setData(json.data ?? []);
      setTotal(json.total ?? 0);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  }, [ruleId, pagination, sorting, debouncedSearch]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  // Reset page when filters change
  useEffect(() => {
    setPagination((prev) => ({ ...prev, pageIndex: 0 }));
  }, [debouncedSearch]);

  const pageCount = Math.ceil(total / pagination.pageSize);

  const table = useReactTable({
    data,
    columns,
    pageCount,
    state: { pagination, sorting },
    onPaginationChange: setPagination,
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    manualPagination: true,
    manualSorting: true,
    getRowId: (row) => row.row_key,
  });

  if (!ruleId) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        Select a rule to view its documents
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      <div className="border-b px-3 py-3">
        <div className="space-y-3">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h2 className="truncate text-sm font-semibold">
                  {selectedRule?.name ??
                    (ruleLoading ? "Loading rule..." : "Selected rule")}
                </h2>
                {selectedRule && (
                  <Badge
                    variant={
                      selectedRule.rule_sql_mode === "select_v1"
                        ? "secondary"
                        : "outline"
                    }
                    className="text-[10px]"
                  >
                    {selectedRule.rule_sql_mode}
                  </Badge>
                )}
                {selectedRule?.manual_migration_required && (
                  <Badge variant="destructive" className="text-[10px]">
                    legacy
                  </Badge>
                )}
              </div>
              {selectedRule?.description && (
                <p className="mt-1 text-xs text-muted-foreground">
                  {selectedRule.description}
                </p>
              )}
            </div>
            {selectedRule && (
              <Badge variant="outline" className="font-mono text-[10px]">
                P{selectedRule.priority}
              </Badge>
            )}
          </div>
          {selectedRule ? (
            <RuleSqlViewer
              key={selectedRule.id}
              sql={selectedRule.match_sql ?? selectedRule.legacy_where_sql}
              sqlLabel={
                selectedRule.match_sql ? "match_sql" : "legacy_where_sql"
              }
              defaultOpen
            />
          ) : ruleLoading ? (
            <Skeleton className="h-20 w-full" />
          ) : null}
          <div className="flex items-center gap-2">
            <Input
              placeholder="Search..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="h-8 w-[160px] text-xs"
            />
          </div>
        </div>
      </div>
      <div ref={scrollRef} className="flex-1 min-h-0 overflow-auto">
        <div className="rounded-md">
          <Table>
            <TableHeader className="sticky top-0 z-10 bg-background">
              {table.getHeaderGroups().map((headerGroup) => (
                <TableRow key={headerGroup.id}>
                  {headerGroup.headers.map((header) => (
                    <TableHead key={header.id} className="text-xs h-8">
                      {header.isPlaceholder ? null : header.column.getCanSort() ? (
                        <Button
                          variant="ghost"
                          size="sm"
                          className="-ml-3 h-7 text-xs"
                          onClick={() => header.column.toggleSorting()}
                        >
                          {flexRender(
                            header.column.columnDef.header,
                            header.getContext()
                          )}
                          {header.column.getIsSorted() === "asc" ? (
                            <ArrowUp className="ml-1 h-3 w-3" />
                          ) : header.column.getIsSorted() === "desc" ? (
                            <ArrowDown className="ml-1 h-3 w-3" />
                          ) : (
                            <ArrowUpDown className="ml-1 h-3 w-3" />
                          )}
                        </Button>
                      ) : (
                        flexRender(
                          header.column.columnDef.header,
                          header.getContext()
                        )
                      )}
                    </TableHead>
                  ))}
                </TableRow>
              ))}
            </TableHeader>
            <TableBody>
              {loading ? (
                Array.from({ length: 10 }).map((_, i) => (
                  <TableRow key={i}>
                    {columns.map((_, j) => (
                      <TableCell key={j} className="py-1.5">
                        <Skeleton className="h-4 w-full" />
                      </TableCell>
                    ))}
                  </TableRow>
                ))
              ) : table.getRowModel().rows.length === 0 ? (
                <TableRow>
                  <TableCell
                    colSpan={columns.length}
                    className="h-24 text-center text-sm"
                  >
                    No documents match this rule.
                  </TableCell>
                </TableRow>
              ) : (
                table.getRowModel().rows.map((row) => (
                  <TableRow
                    key={row.id}
                    className={`cursor-pointer ${
                      selectedRowKey === row.id ? "bg-accent" : ""
                    }`}
                    onClick={() => onSelectRow(row.id, row.original.filename)}
                  >
                    {row.getVisibleCells().map((cell) => (
                      <TableCell key={cell.id} className="py-1.5 text-xs">
                        {flexRender(
                          cell.column.columnDef.cell,
                          cell.getContext()
                        )}
                      </TableCell>
                    ))}
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </div>
      </div>
      <div className="flex items-center justify-between border-t px-3 py-1.5">
        <span className="text-xs text-muted-foreground">
          {total.toLocaleString()} docs
        </span>
        <div className="flex items-center gap-1">
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6"
            onClick={() => table.setPageIndex(0)}
            disabled={!table.getCanPreviousPage()}
          >
            <ChevronsLeft className="h-3 w-3" />
          </Button>
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6"
            onClick={() => table.previousPage()}
            disabled={!table.getCanPreviousPage()}
          >
            <ChevronLeft className="h-3 w-3" />
          </Button>
          <span className="text-xs px-1">
            {pagination.pageIndex + 1}/{pageCount || 1}
          </span>
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6"
            onClick={() => table.nextPage()}
            disabled={!table.getCanNextPage()}
          >
            <ChevronRight className="h-3 w-3" />
          </Button>
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6"
            onClick={() => table.setPageIndex(pageCount - 1)}
            disabled={!table.getCanNextPage()}
          >
            <ChevronsRight className="h-3 w-3" />
          </Button>
        </div>
      </div>
    </div>
  );
}
