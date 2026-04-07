package cmd

import (
	"fmt"

	"github.com/open-legal-rag/ws/api"
	"github.com/open-legal-rag/ws/config"
	"github.com/spf13/cobra"
)

var doneCmd = &cobra.Command{
	Use:   "done",
	Short: "Close the active session",
	Long:  `Commit changes, push the session branch, and close the session.`,
	RunE: func(cmd *cobra.Command, args []string) error {
		token, err := config.GetToken()
		if err != nil {
			return err
		}
		serverURL, err := config.GetServerURL()
		if err != nil {
			return err
		}
		sessionID, err := config.GetSessionID()
		if err != nil {
			return err
		}

		client := api.NewClient(serverURL, token)
		fmt.Printf("Closing session %s...\n", sessionID)

		if err := client.DeleteSession(sessionID); err != nil {
			return fmt.Errorf("cannot close session: %w", err)
		}

		// Clear session from config
		cfg, err := config.Load()
		if err == nil {
			cfg.SessionID = ""
			config.Save(cfg)
		}

		fmt.Println("Session closed. Changes committed and pushed.")
		return nil
	},
}

func init() {
	rootCmd.AddCommand(doneCmd)
}
