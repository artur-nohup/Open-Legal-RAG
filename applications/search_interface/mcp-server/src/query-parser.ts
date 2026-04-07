/**
 * Unified Query DSL Parser
 *
 * Syntax:
 *   [weight*]K:(keyword query)   — keyword leg (ES query_string syntax)
 *   [weight*]S:(semantic query)   — semantic leg (gets embedded for kNN)
 *   plain text                    — hybrid: runs as both keyword AND semantic (1:1)
 *
 * Examples:
 *   "confidentiality"                         → hybrid (K+S equal weight)
 *   "K:(confidentiality AND NOT disclosure)"   → keyword only
 *   "S:(clause about protecting information)"  → semantic only
 *   "3*K:(termination) S:(end of agreement)"   → keyword-heavy (3:1)
 */

export interface QueryPart {
  text: string;
  weight: number;
}

export interface ParsedQuery {
  keywordParts: QueryPart[];
  semanticParts: QueryPart[];
  plainText: string;
  totalKeywordWeight: number;
  totalSemanticWeight: number;
}

/**
 * Try to match a K:( or S:( block (with optional weight prefix) at position `pos`.
 * Returns the parsed block and the index after the closing paren, or null.
 */
function matchBlock(
  input: string,
  pos: number
): { type: "K" | "S"; weight: number; content: string; endIndex: number } | null {
  const remaining = input.slice(pos);

  // Try weight*K:( or weight*S:(
  const weighted = remaining.match(/^(\d+(?:\.\d+)?)\*([KS]):\(/);
  if (weighted) {
    const weight = parseFloat(weighted[1]);
    const type = weighted[2] as "K" | "S";
    return extractParenContent(input, pos + weighted[0].length, type, weight);
  }

  // Try K:( or S:( without weight
  const unweighted = remaining.match(/^([KS]):\(/);
  if (unweighted) {
    const type = unweighted[1] as "K" | "S";
    return extractParenContent(input, pos + unweighted[0].length, type, 1);
  }

  return null;
}

/** Starting right after the opening `(`, find the matching `)` counting depth. */
function extractParenContent(
  input: string,
  start: number,
  type: "K" | "S",
  weight: number
): { type: "K" | "S"; weight: number; content: string; endIndex: number } | null {
  let depth = 1;
  let i = start;

  while (i < input.length && depth > 0) {
    if (input[i] === "(") depth++;
    else if (input[i] === ")") depth--;
    if (depth > 0) i++;
  }

  if (depth !== 0) return null; // unmatched paren — treat as plain text

  const content = input.slice(start, i).trim();
  return { type, weight, content, endIndex: i + 1 };
}

export function parseQuery(input: string): ParsedQuery {
  const keywordParts: QueryPart[] = [];
  const semanticParts: QueryPart[] = [];
  const plainChars: string[] = [];

  let i = 0;
  while (i < input.length) {
    const block = matchBlock(input, i);
    if (block) {
      if (block.content) {
        if (block.type === "K") {
          keywordParts.push({ text: block.content, weight: block.weight });
        } else {
          semanticParts.push({ text: block.content, weight: block.weight });
        }
      }
      i = block.endIndex;
    } else {
      plainChars.push(input[i]);
      i++;
    }
  }

  const plainText = plainChars.join("").trim().replace(/\s+/g, " ");

  // Plain text handling
  if (plainText) {
    if (keywordParts.length === 0 && semanticParts.length === 0) {
      // No explicit blocks → treat plain text as hybrid (keyword + semantic, equal weight)
      keywordParts.push({ text: plainText, weight: 1 });
      semanticParts.push({ text: plainText, weight: 1 });
    } else {
      // Explicit blocks exist → append plain text to keyword parts
      keywordParts.push({ text: plainText, weight: 1 });
    }
  }

  return {
    keywordParts,
    semanticParts,
    plainText,
    totalKeywordWeight: keywordParts.reduce((sum, p) => sum + p.weight, 0),
    totalSemanticWeight: semanticParts.reduce((sum, p) => sum + p.weight, 0),
  };
}
