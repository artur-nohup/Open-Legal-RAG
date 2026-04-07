const PROTECTED_METADATA_FIELDS = [
  "dossier_id",
  "dossier_name",
  "dossier_reference",
] as const;

const PROTECTED_FIELD_SET = new Set<string>(PROTECTED_METADATA_FIELDS);

export function isProtectedMetadataField(field: string): boolean {
  return PROTECTED_FIELD_SET.has(field);
}

export function listProtectedMetadataFields(): string[] {
  return [...PROTECTED_METADATA_FIELDS];
}
