import { DataTable } from "@/components/documents/data-table";

export default function DocumentsPage() {
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Document Explorer</h1>
      <DataTable />
    </div>
  );
}
