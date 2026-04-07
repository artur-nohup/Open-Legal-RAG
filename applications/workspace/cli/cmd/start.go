package cmd

import (
	"fmt"
	"time"

	"github.com/open-legal-rag/ws/api"
	"github.com/open-legal-rag/ws/config"
	"github.com/spf13/cobra"
)

var startCmd = &cobra.Command{
	Use:   "start",
	Short: "Start a new workspace session",
	Long:  `Create a new session for a task. The session ID is stored for subsequent commands.`,
	RunE: func(cmd *cobra.Command, args []string) error {
		taskID, _ := cmd.Flags().GetString("task")
		if taskID == "" {
			return fmt.Errorf("--task is required")
		}

		token, err := config.GetToken()
		if err != nil {
			return err
		}
		serverURL, err := config.GetServerURL()
		if err != nil {
			return err
		}

		client := api.NewClient(serverURL, token)
		fmt.Printf("Starting session for task '%s'...\n", taskID)

		session, err := client.CreateSession(taskID)
		if err != nil {
			return fmt.Errorf("cannot create session: %w", err)
		}

		// Store session ID in config
		cfg, err := config.Load()
		if err != nil {
			cfg = &config.Config{}
		}
		cfg.SessionID = session.SessionID
		if err := config.Save(cfg); err != nil {
			return fmt.Errorf("cannot save session: %w", err)
		}

		fmt.Printf("Session started: %s\n", session.SessionID)
		fmt.Printf("  Task:    %s\n", session.TaskID)
		fmt.Printf("  Status:  %s\n", session.Status)

		// Wait for worker to connect (poll until ready)
		fmt.Print("Waiting for worker to connect...")
		for i := 0; i < 60; i++ {
			time.Sleep(2 * time.Second)
			s, err := client.GetSession(session.SessionID)
			if err == nil && s.Status == "ready" {
				fmt.Println(" ready!")

				quiet, _ := cmd.Flags().GetBool("quiet")
				if !quiet {
					guide, err := client.GetTaskGuide(taskID)
					if err == nil {
						fmt.Println()
						printGuide(guide, taskID)
					}
				}

				fmt.Println("Commands: ws <command> | ws skills | ws memories | ws guide | ws validate")
				fmt.Println("Close session: ws done")
				return nil
			}
			if err == nil && (s.Status == "failed" || s.Status == "closed") {
				fmt.Println(" failed!")
				return fmt.Errorf("session failed to start (status: %s)", s.Status)
			}
			fmt.Print(".")
		}

		fmt.Println(" timeout!")
		fmt.Println("Worker did not connect within 120s. Session may still start -- check with: ws sessions")
		return nil
	},
}

func init() {
	startCmd.Flags().String("task", "", "Task ID to create a session for")
	startCmd.Flags().BoolP("quiet", "q", false, "Suppress guide output")
	rootCmd.AddCommand(startCmd)
}
