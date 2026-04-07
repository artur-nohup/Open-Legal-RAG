package main

import (
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	_ "modernc.org/sqlite"
)

const (
	chunkSize     = 400 // ~400 tokens (characters / 4 as rough estimate)
	chunkOverlap  = 80  // ~80 token overlap
	charsPerToken = 4
)

// Chunk represents a text chunk from a workspace file.
type Chunk struct {
	FilePath string
	Line     int
	Text     string
	Hash     string
}

func runIndex(dbPath, workspaceDir string) error {
	db, err := sql.Open("sqlite", dbPath)
	if err != nil {
		return fmt.Errorf("cannot open database: %w", err)
	}
	defer db.Close()

	if err := initDB(db); err != nil {
		return fmt.Errorf("cannot initialize database: %w", err)
	}

	// Collect existing hashes to skip re-embedding
	existingHashes, err := getExistingHashes(db)
	if err != nil {
		return fmt.Errorf("cannot read existing hashes: %w", err)
	}

	// Walk workspace and chunk files
	var newChunks []Chunk
	var allChunks []Chunk

	err = filepath.Walk(workspaceDir, func(path string, info os.FileInfo, err error) error {
		if err != nil {
			return nil // Skip inaccessible files
		}
		if info.IsDir() {
			// Skip hidden dirs and .git
			base := filepath.Base(path)
			if strings.HasPrefix(base, ".") {
				return filepath.SkipDir
			}
			return nil
		}

		// Only index text files
		ext := strings.ToLower(filepath.Ext(path))
		if !isIndexable(ext) {
			return nil
		}

		relPath, _ := filepath.Rel(workspaceDir, path)

		content, err := os.ReadFile(path)
		if err != nil {
			return nil
		}

		textContent := string(content)

		// For .md files in skills/ or memories/, parse frontmatter
		if ext == ".md" && isSkillOrMemory(relPath) {
			fm, body, found := ParseFrontmatter(textContent)
			if found && fm.Name != "" {
				// Determine type
				fileType := "skill"
				if strings.HasPrefix(relPath, "memories") {
					fileType = "memory"
				}

				// Upsert metadata
				tagsJSON, _ := json.Marshal(fm.Tags)
				upsertMetadata(db, relPath, fileType, fm.Name, fm.Description, string(tagsJSON))

				// Create synthetic metadata chunk
				tagsStr := strings.Join(fm.Tags, ", ")
				syntheticText := fmt.Sprintf("[%s] name: %s | description: %s | tags: %s",
					fileType, fm.Name, fm.Description, tagsStr)
				synChunk := chunkText(relPath, syntheticText)
				for _, c := range synChunk {
					allChunks = append(allChunks, c)
					if _, exists := existingHashes[c.Hash]; !exists {
						newChunks = append(newChunks, c)
					}
				}

				// Chunk body only (without frontmatter)
				if strings.TrimSpace(body) != "" {
					bodyChunks := chunkText(relPath, body)
					for _, c := range bodyChunks {
						allChunks = append(allChunks, c)
						if _, exists := existingHashes[c.Hash]; !exists {
							newChunks = append(newChunks, c)
						}
					}
				}
				return nil
			}
		}

		// Default: index full content
		chunks := chunkText(relPath, textContent)
		for _, c := range chunks {
			allChunks = append(allChunks, c)
			if _, exists := existingHashes[c.Hash]; !exists {
				newChunks = append(newChunks, c)
			}
		}
		return nil
	})
	if err != nil {
		return fmt.Errorf("cannot walk workspace: %w", err)
	}

	fmt.Printf("Found %d chunks total, %d new (need embedding)\n", len(allChunks), len(newChunks))

	// Embed new chunks
	if len(newChunks) > 0 {
		embeddings, err := embedChunks(newChunks)
		if err != nil {
			return fmt.Errorf("embedding failed: %w", err)
		}

		// Store new chunks with embeddings
		if err := storeChunks(db, newChunks, embeddings); err != nil {
			return fmt.Errorf("cannot store chunks: %w", err)
		}
	}

	// Clean up chunks that no longer exist in the workspace
	if err := pruneStale(db, allChunks); err != nil {
		return fmt.Errorf("cannot prune stale chunks: %w", err)
	}

	// Clean up metadata for deleted files
	if err := pruneStaleMetadata(db, workspaceDir); err != nil {
		return fmt.Errorf("cannot prune stale metadata: %w", err)
	}

	fmt.Printf("Index complete: %d chunks indexed\n", len(allChunks))
	return nil
}

func initDB(db *sql.DB) error {
	// Main chunks table
	_, err := db.Exec(`
		CREATE TABLE IF NOT EXISTS chunks (
			hash TEXT PRIMARY KEY,
			file_path TEXT NOT NULL,
			line_number INTEGER NOT NULL,
			text TEXT NOT NULL,
			embedding BLOB
		)
	`)
	if err != nil {
		return err
	}

	// FTS5 virtual table for keyword search
	_, err = db.Exec(`
		CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
			hash UNINDEXED,
			file_path,
			text,
			content='chunks',
			content_rowid='rowid'
		)
	`)
	if err != nil {
		return err
	}

	// Metadata table for skills and memories
	_, err = db.Exec(`
		CREATE TABLE IF NOT EXISTS metadata (
			file_path TEXT PRIMARY KEY,
			type TEXT NOT NULL,
			name TEXT NOT NULL,
			description TEXT NOT NULL,
			tags TEXT NOT NULL DEFAULT '[]'
		)
	`)
	if err != nil {
		return err
	}

	// Triggers to keep FTS in sync
	db.Exec(`
		CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
			INSERT INTO chunks_fts(rowid, hash, file_path, text)
			VALUES (new.rowid, new.hash, new.file_path, new.text);
		END
	`)
	db.Exec(`
		CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
			INSERT INTO chunks_fts(chunks_fts, rowid, hash, file_path, text)
			VALUES ('delete', old.rowid, old.hash, old.file_path, old.text);
		END
	`)

	return nil
}

func getExistingHashes(db *sql.DB) (map[string]bool, error) {
	rows, err := db.Query("SELECT hash FROM chunks WHERE embedding IS NOT NULL")
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	hashes := make(map[string]bool)
	for rows.Next() {
		var h string
		if err := rows.Scan(&h); err != nil {
			return nil, err
		}
		hashes[h] = true
	}
	return hashes, nil
}

func chunkText(filePath, content string) []Chunk {
	var chunks []Chunk

	charSize := chunkSize * charsPerToken
	charOverlap := chunkOverlap * charsPerToken

	if len(content) <= charSize {
		// Small file -- single chunk
		hash := sha256Hash(content)
		chunks = append(chunks, Chunk{
			FilePath: filePath,
			Line:     1,
			Text:     content,
			Hash:     hash,
		})
		return chunks
	}

	// Sliding window chunking
	pos := 0
	for pos < len(content) {
		end := pos + charSize
		if end > len(content) {
			end = len(content)
		}

		text := content[pos:end]

		// Count line number at this position
		lineNum := 1 + strings.Count(content[:pos], "\n")

		hash := sha256Hash(text)
		chunks = append(chunks, Chunk{
			FilePath: filePath,
			Line:     lineNum,
			Text:     text,
			Hash:     hash,
		})

		pos += charSize - charOverlap
		if pos >= len(content) {
			break
		}
	}

	return chunks
}

func sha256Hash(text string) string {
	h := sha256.Sum256([]byte(text))
	return hex.EncodeToString(h[:])
}

func isIndexable(ext string) bool {
	switch ext {
	case ".md", ".txt", ".py", ".go", ".js", ".ts", ".yaml", ".yml",
		".json", ".toml", ".cfg", ".ini", ".sh", ".bash", ".zsh",
		".tf", ".hcl", ".sql", ".html", ".css", ".xml", ".csv",
		".rst", ".org", ".tex", ".r", ".rb", ".java", ".c", ".h",
		".cpp", ".hpp", ".rs", ".swift", ".kt", ".scala", ".lua",
		".pl", ".pm", ".dockerfile", "":
		return true
	}
	return false
}

func storeChunks(db *sql.DB, chunks []Chunk, embeddings [][]float32) error {
	tx, err := db.Begin()
	if err != nil {
		return err
	}
	defer tx.Rollback()

	stmt, err := tx.Prepare(`
		INSERT OR REPLACE INTO chunks (hash, file_path, line_number, text, embedding)
		VALUES (?, ?, ?, ?, ?)
	`)
	if err != nil {
		return err
	}
	defer stmt.Close()

	for i, chunk := range chunks {
		var embBlob []byte
		if i < len(embeddings) && embeddings[i] != nil {
			embBlob = float32sToBytes(embeddings[i])
		}
		if _, err := stmt.Exec(chunk.Hash, chunk.FilePath, chunk.Line, chunk.Text, embBlob); err != nil {
			return err
		}
	}

	return tx.Commit()
}

func pruneStale(db *sql.DB, currentChunks []Chunk) error {
	current := make(map[string]bool)
	for _, c := range currentChunks {
		current[c.Hash] = true
	}

	rows, err := db.Query("SELECT hash FROM chunks")
	if err != nil {
		return err
	}
	defer rows.Close()

	var toDelete []string
	for rows.Next() {
		var h string
		if err := rows.Scan(&h); err != nil {
			return err
		}
		if !current[h] {
			toDelete = append(toDelete, h)
		}
	}

	for _, h := range toDelete {
		db.Exec("DELETE FROM chunks WHERE hash = ?", h)
	}

	if len(toDelete) > 0 {
		fmt.Printf("Pruned %d stale chunks\n", len(toDelete))
	}
	return nil
}

// isSkillOrMemory returns true if the relative path is under skills/ or memories/.
func isSkillOrMemory(relPath string) bool {
	return strings.HasPrefix(relPath, "skills/") || strings.HasPrefix(relPath, "memories/") ||
		strings.HasPrefix(relPath, "skills"+string(filepath.Separator)) ||
		strings.HasPrefix(relPath, "memories"+string(filepath.Separator))
}

func upsertMetadata(db *sql.DB, filePath, fileType, name, description, tagsJSON string) {
	db.Exec(`
		INSERT INTO metadata (file_path, type, name, description, tags)
		VALUES (?, ?, ?, ?, ?)
		ON CONFLICT(file_path) DO UPDATE SET
			type = excluded.type,
			name = excluded.name,
			description = excluded.description,
			tags = excluded.tags
	`, filePath, fileType, name, description, tagsJSON)
}

func pruneStaleMetadata(db *sql.DB, workspaceDir string) error {
	rows, err := db.Query("SELECT file_path FROM metadata")
	if err != nil {
		return err
	}
	defer rows.Close()

	var toDelete []string
	for rows.Next() {
		var fp string
		if err := rows.Scan(&fp); err != nil {
			return err
		}
		absPath := filepath.Join(workspaceDir, fp)
		if _, err := os.Stat(absPath); os.IsNotExist(err) {
			toDelete = append(toDelete, fp)
		}
	}

	for _, fp := range toDelete {
		db.Exec("DELETE FROM metadata WHERE file_path = ?", fp)
	}

	if len(toDelete) > 0 {
		fmt.Printf("Pruned %d stale metadata entries\n", len(toDelete))
	}
	return nil
}
