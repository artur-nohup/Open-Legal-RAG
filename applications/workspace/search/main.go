package main

import (
	"fmt"
	"os"
	"strings"
)

func main() {
	if len(os.Args) < 2 {
		printUsage()
		os.Exit(1)
	}

	dbPath := os.Getenv("SEARCH_DB")
	if dbPath == "" {
		// Check .ws/ first (file may be hidden from agent via task.toml)
		wsPath := "/workspace/.ws/.search.db"
		if _, err := os.Stat(wsPath); err == nil {
			dbPath = wsPath
		} else {
			dbPath = "/workspace/.search.db"
		}
	}

	workspaceDir := os.Getenv("WORKSPACE_DIR")
	if workspaceDir == "" {
		workspaceDir = "/workspace"
	}

	switch os.Args[1] {
	case "index":
		if err := runIndex(dbPath, workspaceDir); err != nil {
			fmt.Fprintf(os.Stderr, "Error: %v\n", err)
			os.Exit(1)
		}
	case "query":
		if len(os.Args) < 3 {
			fmt.Fprintln(os.Stderr, "Usage: search query <text>")
			os.Exit(1)
		}
		query := strings.Join(os.Args[2:], " ")
		if err := runQuery(dbPath, query); err != nil {
			fmt.Fprintf(os.Stderr, "Error: %v\n", err)
			os.Exit(1)
		}
	case "validate":
		if err := runValidate(workspaceDir, os.Args[2:]); err != nil {
			fmt.Fprintf(os.Stderr, "Error: %v\n", err)
			os.Exit(1)
		}
	case "new":
		if err := runNew(workspaceDir, os.Args[2:]); err != nil {
			fmt.Fprintf(os.Stderr, "Error: %v\n", err)
			os.Exit(1)
		}
	default:
		printUsage()
		os.Exit(1)
	}
}

func printUsage() {
	fmt.Fprintln(os.Stderr, "Usage:")
	fmt.Fprintln(os.Stderr, "  search index                    Index workspace files into search database")
	fmt.Fprintln(os.Stderr, "  search query <text>             Search indexed files")
	fmt.Fprintln(os.Stderr, "  search validate [file...]       Validate frontmatter in skill/memory files")
	fmt.Fprintln(os.Stderr, "  search new skill|memory <name>  Create a new skill or memory file")
}
