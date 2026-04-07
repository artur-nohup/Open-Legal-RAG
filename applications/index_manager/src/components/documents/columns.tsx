"use client";

import { ColumnDef } from "@tanstack/react-table";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import type { DocumentRow } from "@/lib/types";

type StepStatus = "idle" | "queued" | "done" | "error" | "stopped";

function getStepStatus(row: Record<string, unknown>, prefix: string): StepStatus {
  if (row[`${prefix}_error`]) return "error";
  if (row[`${prefix}_stopped`]) return "stopped";
  if (row[`${prefix}_done`]) return "done";
  if (row[`${prefix}_should`]) return "queued";
  return "idle";
}

const stepVariant: Record<StepStatus, "default" | "secondary" | "destructive" | "outline"> = {
  idle: "outline",
  queued: "secondary",
  done: "default",
  error: "destructive",
  stopped: "destructive",
};

// Extended document row that includes step state from LEFT JOINs
export const columns: ColumnDef<DocumentRow>[] = [
  {
    id: "select",
    header: ({ table }) => (
      <Checkbox
        checked={
          table.getIsAllPageRowsSelected() ||
          (table.getIsSomePageRowsSelected() && "indeterminate")
        }
        onCheckedChange={(value) => table.toggleAllPageRowsSelected(!!value)}
        aria-label="Select all"
      />
    ),
    cell: ({ row }) => (
      <Checkbox
        checked={row.getIsSelected()}
        onCheckedChange={(value) => row.toggleSelected(!!value)}
        aria-label="Select row"
      />
    ),
    enableSorting: false,
  },
  {
    accessorKey: "filename",
    header: "Filename",
    cell: ({ row }) => (
      <span className="max-w-[300px] truncate font-medium block">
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
    accessorKey: "dossier_name",
    header: "Dossier",
    cell: ({ row }) => (
      <span className="max-w-[200px] truncate block">
        {row.getValue("dossier_name") || "\u2014"}
      </span>
    ),
  },
  {
    id: "pipeline",
    header: "Pipeline",
    cell: ({ row }) => {
      const data = row.original as DocumentRow & Record<string, unknown>;
      const steps = [
        { id: "extraction", label: "Ext" },
        { id: "field_extraction", label: "FE" },
        { id: "chunking", label: "Chk" },
        { id: "anonymisation", label: "Ano" },
        { id: "embedding", label: "Emb" },
      ];
      const activeSteps = steps.filter((s) => {
        const status = getStepStatus(data, s.id);
        return status !== "idle";
      });
      if (activeSteps.length === 0) return <span className="text-muted-foreground">{"\u2014"}</span>;
      return (
        <div className="flex flex-wrap gap-1">
          {activeSteps.map((s) => {
            const status = getStepStatus(data, s.id);
            return (
              <Badge key={s.id} variant={stepVariant[status]} className="text-[10px] px-1 py-0">
                {s.label}:{status}
              </Badge>
            );
          })}
        </div>
      );
    },
  },
  {
    accessorKey: "modify_date",
    header: "Modified",
    cell: ({ row }) => {
      const val = row.getValue("modify_date") as string | null;
      return val || "\u2014";
    },
  },
];
