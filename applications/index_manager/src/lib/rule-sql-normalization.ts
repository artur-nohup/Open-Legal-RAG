const EXTENSION_VALUE_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;

function normalizeExtensionLiteral(literal: string): string {
  if (!literal.startsWith(".")) return literal;
  const withoutDot = literal.slice(1);
  if (!withoutDot || !EXTENSION_VALUE_PATTERN.test(withoutDot)) {
    return literal;
  }
  return withoutDot;
}

// Normalize extension literals in common extension predicates so users and models
// can write either '.pdf' or 'pdf'. Stored values in document_metadata are dotless.
export function normalizeRuleSql(ruleSql: string): string {
  let normalized = ruleSql;

  normalized = normalized.replace(
    /((?:\b[a-zA-Z_][\w]*\.)?extension\b\s*(?:=|<>|!=|LIKE|NOT\s+LIKE)\s*)'([^']*)'/gi,
    (_match, prefix: string, literal: string) =>
      `${prefix}'${normalizeExtensionLiteral(literal)}'`
  );

  normalized = normalized.replace(
    /((?:\b[a-zA-Z_][\w]*\.)?extension\b\s*(?:NOT\s+)?IN\s*\()([^)]*)(\))/gi,
    (_match, open: string, list: string, close: string) => {
      const normalizedList = list.replace(
        /'([^']*)'/g,
        (_literalMatch, literal: string) => `'${normalizeExtensionLiteral(literal)}'`
      );
      return `${open}${normalizedList}${close}`;
    }
  );

  return normalized;
}

// Backward-compatible alias while the app finishes migrating off the old name.
export const normalizeRuleWhereSql = normalizeRuleSql;
