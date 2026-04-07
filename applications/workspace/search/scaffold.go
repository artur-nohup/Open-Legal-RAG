package main

import (
	"fmt"
	"os"
	"path/filepath"
)

func runNew(workspaceDir string, args []string) error {
	if len(args) < 2 {
		return fmt.Errorf("usage: search new skill|memory <name>")
	}

	kind := args[0]
	name := args[1]

	var dir string
	var body string

	switch kind {
	case "skill":
		dir = "skills"
		body = "\n## When to use\n\n## Instructions\n"
	case "memory":
		dir = "memories"
		body = "\n"
	default:
		return fmt.Errorf("unknown type %q: must be 'skill' or 'memory'", kind)
	}

	dirPath := filepath.Join(workspaceDir, dir)
	if err := os.MkdirAll(dirPath, 0755); err != nil {
		return fmt.Errorf("cannot create directory %s: %w", dir, err)
	}

	filePath := filepath.Join(dirPath, name+".md")

	if _, err := os.Stat(filePath); err == nil {
		return fmt.Errorf("file already exists: %s/%s.md", dir, name)
	}

	fm := &Frontmatter{
		Name:        name,
		Description: "",
		Tags:        []string{},
	}

	content := RenderFrontmatter(fm, body)

	if err := os.WriteFile(filePath, []byte(content), 0644); err != nil {
		return fmt.Errorf("cannot write file: %w", err)
	}

	fmt.Printf("Created %s/%s.md\n", dir, name)
	return nil
}
