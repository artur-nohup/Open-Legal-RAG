/**
 * Shared command-validation utilities for MCP tools that shell out.
 *
 * Used by pipe_data and manage_rules(action='patch').
 */

export const BLOCKED_COMMANDS = new Set([
  "rm", "mv", "cp", "dd", "mkfs", "curl", "wget", "nc",
  "python", "python3", "node", "bash", "sh", "zsh",
  "eval", "exec", "sudo", "chmod", "chown",
  "env", "xargs", "perl", "ruby", "command",
  // File-reading commands — data arrives via stdin, so these are only useful
  // for reading arbitrary files off disk which we want to prevent.
  "less", "more", "tee",
]);

/**
 * Validate a shell command string against the blocklist.
 *
 * Checks:
 *  - Every pipe-segment's leading binary against BLOCKED_COMMANDS
 *  - Command substitution via $() or backticks
 *  - Output redirection via > or >>
 *
 * Returns a human-readable error string, or null if the command is allowed.
 */
export function validateCommand(command: string): string | null {
  if (!command?.trim()) return "command cannot be empty";

  // Block command substitution patterns
  if (/\$\(/.test(command)) {
    return "Command substitution $() is not allowed.";
  }
  if (/`/.test(command)) {
    return "Backtick command substitution is not allowed.";
  }

  // Block output redirection — but allow > inside quoted strings (e.g. jq 'select(.x > 0)')
  // Strip single- and double-quoted segments, then check for bare > or >>
  const unquoted = command.replace(/'[^']*'/g, "").replace(/"[^"]*"/g, "");
  if (/>{1,2}/.test(unquoted)) {
    return "Output redirection (> / >>) is not allowed.";
  }

  // Check each pipe segment's leading command
  const pipeSegments = command.split("|").map(s => s.trim());
  for (const segment of pipeSegments) {
    const firstWord = segment.split(/\s+/)[0];
    // Handle path-qualified commands like /usr/bin/python
    const basename = firstWord.split("/").pop() || firstWord;
    if (BLOCKED_COMMANDS.has(basename)) {
      return `Command '${basename}' is not allowed. Use read-only tools like head, tail, grep, jq, wc, sort, uniq, cut, sed.`;
    }
  }

  return null;
}
