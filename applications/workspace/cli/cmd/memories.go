package cmd

import (
	"fmt"
	"strings"

	"github.com/open-legal-rag/ws/api"
	"github.com/open-legal-rag/ws/config"
	"github.com/spf13/cobra"
)

var memoriesCmd = &cobra.Command{
	Use:   "memories",
	Short: "List memories for a task",
	Long:  `List all memories available for a task. Uses the active session's task unless --task is specified.`,
	RunE: func(cmd *cobra.Command, args []string) error {
		token, err := config.GetToken()
		if err != nil {
			return err
		}
		serverURL, err := config.GetServerURL()
		if err != nil {
			return err
		}

		client := api.NewClient(serverURL, token)

		taskID, err := resolveTaskID(cmd, client)
		if err != nil {
			return err
		}

		memories, err := client.ListMemories(taskID)
		if err != nil {
			return fmt.Errorf("cannot list memories: %w", err)
		}

		if len(memories) == 0 {
			fmt.Println("No memories found.")
			return nil
		}

		for _, m := range memories {
			tags := ""
			if len(m.Tags) > 0 {
				tags = fmt.Sprintf("[%s]", strings.Join(m.Tags, ", "))
			}
			desc := m.Description
			if len(desc) > 50 {
				desc = desc[:47] + "..."
			}
			fmt.Printf("  %-20s %-52s %s\n", m.Name, desc, tags)
		}

		return nil
	},
}

func init() {
	memoriesCmd.Flags().String("task", "", "Task ID (defaults to active session's task)")
	rootCmd.AddCommand(memoriesCmd)
}
