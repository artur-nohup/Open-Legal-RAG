package config

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
)

type Config struct {
	Token     string `json:"token,omitempty"`
	ServerURL string `json:"server_url,omitempty"`
	SessionID string `json:"session_id,omitempty"`
	TenantID  string `json:"tenant_id,omitempty"`
	ClientID  string `json:"client_id,omitempty"`
}

const configDir = ".ws"
const configFile = "config.json"

func configPath() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", fmt.Errorf("cannot determine home directory: %w", err)
	}
	return filepath.Join(home, configDir, configFile), nil
}

func Load() (*Config, error) {
	path, err := configPath()
	if err != nil {
		return nil, err
	}

	data, err := os.ReadFile(path)
	if err != nil {
		if os.IsNotExist(err) {
			return &Config{}, nil
		}
		return nil, fmt.Errorf("cannot read config: %w", err)
	}

	var cfg Config
	if err := json.Unmarshal(data, &cfg); err != nil {
		return nil, fmt.Errorf("invalid config file: %w", err)
	}
	return &cfg, nil
}

func Save(cfg *Config) error {
	path, err := configPath()
	if err != nil {
		return err
	}

	dir := filepath.Dir(path)
	if err := os.MkdirAll(dir, 0700); err != nil {
		return fmt.Errorf("cannot create config directory: %w", err)
	}

	data, err := json.MarshalIndent(cfg, "", "  ")
	if err != nil {
		return fmt.Errorf("cannot marshal config: %w", err)
	}

	return os.WriteFile(path, data, 0600)
}

// GetToken returns the auth token, checking WS_TOKEN env var first,
// then falling back to stored config.
func GetToken() (string, error) {
	if token := os.Getenv("WS_TOKEN"); token != "" {
		return token, nil
	}

	cfg, err := Load()
	if err != nil {
		return "", err
	}

	if cfg.Token == "" {
		return "", fmt.Errorf("not logged in. Run 'ws login --token <token>' or set WS_TOKEN env var")
	}
	return cfg.Token, nil
}

// GetServerURL returns the server URL from config or env var.
func GetServerURL() (string, error) {
	if url := os.Getenv("WS_SERVER"); url != "" {
		return url, nil
	}

	cfg, err := Load()
	if err != nil {
		return "", err
	}

	if cfg.ServerURL == "" {
		return "", fmt.Errorf("no server configured. Run 'ws login --token <token> --server <url>'")
	}
	return cfg.ServerURL, nil
}

// GetSessionID returns the active session ID from config.
func GetSessionID() (string, error) {
	if id := os.Getenv("WS_SESSION"); id != "" {
		return id, nil
	}

	cfg, err := Load()
	if err != nil {
		return "", err
	}

	if cfg.SessionID == "" {
		return "", fmt.Errorf("no active session. Run 'ws start --task <id>' first")
	}
	return cfg.SessionID, nil
}
