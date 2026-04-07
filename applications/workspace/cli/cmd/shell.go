package cmd

import (
	"bufio"
	"fmt"
	"os"
	"strings"
	"time"

	"github.com/open-legal-rag/ws/api"
	"github.com/open-legal-rag/ws/config"
	"github.com/spf13/cobra"
)

var shellCmd = &cobra.Command{
	Use:   "shell",
	Short: "Interactive shell mode",
	Long: `Drop into an interactive bash-like prompt where commands are sent
to the remote workspace transparently. Type 'exit' or 'done' to close.`,
	RunE: func(cmd *cobra.Command, args []string) error {
		taskID, _ := cmd.Flags().GetString("task")

		token, err := config.GetToken()
		if err != nil {
			return err
		}
		serverURL, err := config.GetServerURL()
		if err != nil {
			return err
		}

		client := api.NewClient(serverURL, token)

		// If --task provided, start a new session
		if taskID != "" {
			fmt.Printf("Starting session for task '%s'...\n", taskID)
			session, err := client.CreateSession(taskID)
			if err != nil {
				return fmt.Errorf("cannot create session: %w", err)
			}

			cfg, _ := config.Load()
			if cfg == nil {
				cfg = &config.Config{}
			}
			cfg.SessionID = session.SessionID
			config.Save(cfg)

			// Wait for ready
			fmt.Print("Waiting for worker...")
			for i := 0; i < 60; i++ {
				time.Sleep(2 * time.Second)
				s, err := client.GetSession(session.SessionID)
				if err == nil && s.Status == "ready" {
					fmt.Println(" ready!")
					break
				}
				if err == nil && (s.Status == "failed" || s.Status == "closed") {
					fmt.Println(" failed!")
					return fmt.Errorf("session failed to start")
				}
				fmt.Print(".")
			}
		}

		sessionID, err := config.GetSessionID()
		if err != nil {
			return err
		}

		fmt.Printf("Connected to session %s\n", sessionID)
		fmt.Println("Type commands to execute remotely. 'exit' or 'done' to close.")
		fmt.Println()

		scanner := bufio.NewScanner(os.Stdin)
		for {
			fmt.Print("ws> ")
			if !scanner.Scan() {
				break
			}

			line := strings.TrimSpace(scanner.Text())
			if line == "" {
				continue
			}

			if line == "exit" || line == "done" {
				fmt.Printf("Closing session %s...\n", sessionID)
				if err := client.DeleteSession(sessionID); err != nil {
					fmt.Fprintf(os.Stderr, "Warning: %v\n", err)
				}

				cfg, _ := config.Load()
				if cfg != nil {
					cfg.SessionID = ""
					config.Save(cfg)
				}

				fmt.Println("Session closed.")
				return nil
			}

			result, err := client.ExecCommand(sessionID, line, 120)
			if err != nil {
				fmt.Fprintf(os.Stderr, "Error: %v\n", err)
				continue
			}

			if result.Stdout != "" {
				fmt.Print(result.Stdout)
			}
			if result.Stderr != "" {
				fmt.Fprint(os.Stderr, result.Stderr)
			}
		}

		return nil
	},
}

func init() {
	shellCmd.Flags().String("task", "", "Task ID (starts a new session)")
	rootCmd.AddCommand(shellCmd)
}
