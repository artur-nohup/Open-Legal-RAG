package cmd

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"time"

	"github.com/open-legal-rag/ws/config"
	"github.com/spf13/cobra"
)

// deviceCodeResponse is the response from the /devicecode endpoint.
type deviceCodeResponse struct {
	DeviceCode      string `json:"device_code"`
	UserCode        string `json:"user_code"`
	VerificationURI string `json:"verification_uri"`
	ExpiresIn       int    `json:"expires_in"`
	Interval        int    `json:"interval"`
}

// tokenResponse is the response from the /token endpoint.
type tokenResponse struct {
	AccessToken string `json:"access_token"`
	TokenType   string `json:"token_type"`
	ExpiresIn   int    `json:"expires_in"`
	Error       string `json:"error"`
}

var loginCmd = &cobra.Command{
	Use:   "login",
	Short: "Store authentication credentials",
	Long: `Store a bearer token and server URL for future ws commands.

When --token is provided, uses the existing simple flow.
When --token is NOT provided and --tenant/--client-id are available,
starts the Entra ID device code flow for interactive login.`,
	RunE: func(cmd *cobra.Command, args []string) error {
		token, _ := cmd.Flags().GetString("token")
		server, _ := cmd.Flags().GetString("server")
		tenantID, _ := cmd.Flags().GetString("tenant")
		clientID, _ := cmd.Flags().GetString("client-id")

		if server == "" {
			return fmt.Errorf("--server is required (e.g., https://ws-orchestrator.<domain>)")
		}

		cfg, err := config.Load()
		if err != nil {
			cfg = &config.Config{}
		}

		// Store tenant/client for future use
		if tenantID != "" {
			cfg.TenantID = tenantID
		}
		if clientID != "" {
			cfg.ClientID = clientID
		}

		if token != "" {
			// Simple bearer token flow (existing behavior)
			cfg.Token = token
			cfg.ServerURL = server
			if err := config.Save(cfg); err != nil {
				return fmt.Errorf("cannot save config: %w", err)
			}
			fmt.Println("Login successful. Credentials stored in ~/.ws/config.json")
			return nil
		}

		// Try device code flow if tenant and client-id are available
		effectiveTenant := tenantID
		if effectiveTenant == "" {
			effectiveTenant = cfg.TenantID
		}
		effectiveClient := clientID
		if effectiveClient == "" {
			effectiveClient = cfg.ClientID
		}

		if effectiveTenant == "" || effectiveClient == "" {
			return fmt.Errorf("--token is required for non-interactive login, or provide --tenant and --client-id for Entra ID device code flow")
		}

		// Device code flow
		accessToken, err := doDeviceCodeFlow(effectiveTenant, effectiveClient)
		if err != nil {
			return fmt.Errorf("device code flow failed: %w", err)
		}

		cfg.Token = accessToken
		cfg.ServerURL = server
		if err := config.Save(cfg); err != nil {
			return fmt.Errorf("cannot save config: %w", err)
		}

		fmt.Println("Login successful. Credentials stored in ~/.ws/config.json")
		return nil
	},
}

func doDeviceCodeFlow(tenant, clientID string) (string, error) {
	// 1. Request device code
	deviceCodeURL := fmt.Sprintf("https://login.microsoftonline.com/%s/oauth2/v2.0/devicecode", tenant)
	resp, err := http.PostForm(deviceCodeURL, url.Values{
		"client_id": {clientID},
		"scope":     {fmt.Sprintf("api://%s/.default", clientID)},
	})
	if err != nil {
		return "", fmt.Errorf("requesting device code: %w", err)
	}
	defer resp.Body.Close()

	body, err := io.ReadAll(resp.Body)
	if err != nil {
		return "", fmt.Errorf("reading device code response: %w", err)
	}

	if resp.StatusCode != http.StatusOK {
		return "", fmt.Errorf("device code request failed (HTTP %d): %s", resp.StatusCode, string(body))
	}

	var dcResp deviceCodeResponse
	if err := json.Unmarshal(body, &dcResp); err != nil {
		return "", fmt.Errorf("parsing device code response: %w", err)
	}

	// 2. Show instructions to user
	fmt.Printf("\nTo sign in, open %s and enter code: %s\n\n", dcResp.VerificationURI, dcResp.UserCode)
	fmt.Println("Waiting for authorization...")

	// 3. Poll for token
	interval := time.Duration(dcResp.Interval) * time.Second
	if interval == 0 {
		interval = 5 * time.Second
	}
	tokenURL := fmt.Sprintf("https://login.microsoftonline.com/%s/oauth2/v2.0/token", tenant)
	deadline := time.Now().Add(time.Duration(dcResp.ExpiresIn) * time.Second)

	for time.Now().Before(deadline) {
		time.Sleep(interval)

		tokenResp, err := http.PostForm(tokenURL, url.Values{
			"grant_type":  {"urn:ietf:params:oauth:grant-type:device_code"},
			"client_id":   {clientID},
			"device_code": {dcResp.DeviceCode},
		})
		if err != nil {
			return "", fmt.Errorf("polling for token: %w", err)
		}

		tokenBody, err := io.ReadAll(tokenResp.Body)
		tokenResp.Body.Close()
		if err != nil {
			return "", fmt.Errorf("reading token response: %w", err)
		}

		var tResp tokenResponse
		if err := json.Unmarshal(tokenBody, &tResp); err != nil {
			return "", fmt.Errorf("parsing token response: %w", err)
		}

		if tResp.AccessToken != "" {
			return tResp.AccessToken, nil
		}

		switch tResp.Error {
		case "authorization_pending":
			continue
		case "slow_down":
			interval += 5 * time.Second
			continue
		case "expired_token":
			return "", fmt.Errorf("device code expired — please try again")
		default:
			return "", fmt.Errorf("token error: %s", tResp.Error)
		}
	}

	return "", fmt.Errorf("device code expired — please try again")
}

func init() {
	loginCmd.Flags().String("token", "", "Bearer token for authentication (non-interactive)")
	loginCmd.Flags().String("server", "", "Orchestrator server URL")
	loginCmd.Flags().String("tenant", "", "Azure AD tenant ID (for device code flow)")
	loginCmd.Flags().String("client-id", "", "App Registration client ID (for device code flow)")
	rootCmd.AddCommand(loginCmd)
}
