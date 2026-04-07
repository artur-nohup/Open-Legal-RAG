package cmd

import (
	"fmt"
	"strings"

	"github.com/open-legal-rag/ws/api"
	"github.com/open-legal-rag/ws/config"
	"github.com/spf13/cobra"
)

var skillsCmd = &cobra.Command{
	Use:   "skills",
	Short: "List skills for a task",
	Long:  `List all skills available for a task. Uses the active session's task unless --task is specified.`,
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

		skills, err := client.ListSkills(taskID)
		if err != nil {
			return fmt.Errorf("cannot list skills: %w", err)
		}

		if len(skills) == 0 {
			fmt.Println("No skills found.")
			return nil
		}

		for _, s := range skills {
			tags := ""
			if len(s.Tags) > 0 {
				tags = fmt.Sprintf("[%s]", strings.Join(s.Tags, ", "))
			}
			desc := s.Description
			if len(desc) > 50 {
				desc = desc[:47] + "..."
			}
			fmt.Printf("  %-20s %-52s %s\n", s.Name, desc, tags)
		}

		return nil
	},
}

func init() {
	skillsCmd.Flags().String("task", "", "Task ID (defaults to active session's task)")
	rootCmd.AddCommand(skillsCmd)
}
