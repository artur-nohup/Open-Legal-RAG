"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronRight, GitBranch, Minus } from "lucide-react";
import { DOCUMENT_ROOT_PATH } from "@/lib/chunk-utils";
import { ChunkNavigation, NavigationNode } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { ScrollArea } from "@/components/ui/scroll-area";

interface HierarchyTreePanelProps {
  navigation: ChunkNavigation;
  revealedPaths: string[];
  onNavigate: (hierarchyPath: string) => void;
}

interface VisibleTreeNode {
  node: NavigationNode;
  children: VisibleTreeNode[];
  isCurrent: boolean;
  isOnPath: boolean;
  inVisibleScope: boolean;
}

function isSameOrDescendant(path: string, ancestorPath: string): boolean {
  if (ancestorPath === DOCUMENT_ROOT_PATH) return true;
  return path === ancestorPath || path.startsWith(`${ancestorPath}.`);
}

function getParentPath(path: string): string | null {
  if (path === DOCUMENT_ROOT_PATH) return null;
  const lastDot = path.lastIndexOf(".");
  if (lastDot === -1) return DOCUMENT_ROOT_PATH;
  return path.substring(0, lastDot);
}

function buildVisibleTree(
  navigation: ChunkNavigation,
  revealedPaths: Set<string>
): VisibleTreeNode | null {
  const root = navigation.breadcrumb[0];
  if (!root) return null;

  const currentPath = navigation.current.hierarchy_path;
  const breadcrumbPathSet = new Set(
    navigation.breadcrumb.map((node) => node.hierarchy_path)
  );
  const revealRoots = new Set(revealedPaths);
  revealRoots.add(currentPath);

  const build = (node: NavigationNode): VisibleTreeNode | null => {
    const path = node.hierarchy_path;
    const isCurrent = node.hierarchy_path === currentPath;
    const isOnPath = breadcrumbPathSet.has(path);
    // Contextual outline: always show siblings at each breadcrumb level.
    const parentPath = getParentPath(path);
    const isChildOfBreadcrumb = parentPath ? breadcrumbPathSet.has(parentPath) : false;
    const inVisibleScope = [...revealRoots].some((revealedPath) =>
      isSameOrDescendant(path, revealedPath)
    );
    const leadsToVisibleScope = [...revealRoots].some((revealedPath) =>
      isSameOrDescendant(revealedPath, path)
    );

    if (!isOnPath && !isChildOfBreadcrumb && !inVisibleScope && !leadsToVisibleScope) {
      return null;
    }

    const children = node.children
      .map((child) => build(child))
      .filter((child): child is VisibleTreeNode => child !== null);

    return {
      node,
      children,
      isCurrent,
      isOnPath,
      inVisibleScope,
    };
  };

  return build(root);
}

function countNodes(node: VisibleTreeNode): number {
  return 1 + node.children.reduce((sum, child) => sum + countNodes(child), 0);
}

function countDescendants(node: NavigationNode): number {
  return node.children.reduce(
    (sum, child) => sum + 1 + countDescendants(child),
    0
  );
}

function pathLabel(path: string): string {
  return path === DOCUMENT_ROOT_PATH ? "Document" : path;
}

function nodePreview(node: NavigationNode): string {
  if (node.hierarchy_path === DOCUMENT_ROOT_PATH) {
    return "Entire document";
  }

  if (node.is_synthetic && !node.content.trim()) {
    return "Synthetic hierarchy node";
  }

  const firstLine = node.content
    .split(/\r?\n/)
    .map((line) => line.trim())
    .find(Boolean);

  if (!firstLine) {
    return "No text preview";
  }

  const collapsedWhitespace = firstLine.replace(/\s+/g, " ");
  return collapsedWhitespace.length > 84
    ? `${collapsedWhitespace.slice(0, 84).trimEnd()}...`
    : collapsedWhitespace;
}

export function HierarchyTreePanel({
  navigation,
  revealedPaths,
  onNavigate,
}: HierarchyTreePanelProps) {
  const visibleTree = buildVisibleTree(navigation, new Set(revealedPaths));
  const visibleNodeCount = visibleTree ? countNodes(visibleTree) : 0;
  const scopedDescendantCount = countDescendants(navigation.current);
  const docId = navigation.docId;
  const collapseKey = (path: string) => `${docId}:${path}`;
  const [collapsedNodeKeys, setCollapsedNodeKeys] = useState<Set<string>>(new Set());
  const currentNodeRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!currentNodeRef.current) return;
    currentNodeRef.current.scrollIntoView({ block: "center" });
  }, [navigation.current.hierarchy_path, visibleNodeCount]);

  const handleOpenChange = (path: string, open: boolean) => {
    const key = collapseKey(path);
    setCollapsedNodeKeys((previous) => {
      const next = new Set(previous);
      if (open) {
        next.delete(key);
      } else {
        next.add(key);
      }
      return next;
    });
  };

  const renderNode = (item: VisibleTreeNode, level: number) => {
    const path = item.node.hierarchy_path;
    const key = collapseKey(path);
    const hasChildren = item.children.length > 0;
    const open = !collapsedNodeKeys.has(key);

    return (
      <Collapsible
        key={key}
        open={open}
        onOpenChange={(nextOpen) => handleOpenChange(path, nextOpen)}
      >
        <div
          className="space-y-0.5"
          style={{ paddingLeft: `${Math.max(level - 1, 0) * 14}px` }}
        >
          <div
            className={cn(
              "group flex min-w-0 items-start gap-1 rounded-md",
              item.isCurrent ? "bg-primary/10" : "hover:bg-muted/60"
            )}
          >
            {hasChildren ? (
              <CollapsibleTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="mt-1 h-5 w-5 shrink-0 rounded-sm"
                >
                  <ChevronRight
                    className={cn(
                      "h-3.5 w-3.5 text-muted-foreground transition-transform",
                      open && "rotate-90"
                    )}
                  />
                </Button>
              </CollapsibleTrigger>
            ) : (
              <span className="mt-1 flex h-5 w-5 shrink-0 items-center justify-center text-muted-foreground/70">
                <Minus className="h-3 w-3" />
              </span>
            )}

            <button
              type="button"
              ref={item.isCurrent ? currentNodeRef : undefined}
              onClick={() => onNavigate(path)}
              className="flex min-w-0 flex-1 items-start gap-2 py-1.5 pr-2 text-left"
            >
              <span
                className={cn(
                  "mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full",
                  item.isCurrent
                    ? "bg-primary"
                    : item.isOnPath
                      ? "bg-primary/60"
                      : item.inVisibleScope
                        ? "bg-foreground/35"
                        : "bg-muted-foreground/50"
                )}
              />
              <span className="min-w-0 flex-1">
                <span
                  className={cn(
                    "block truncate font-mono text-[11px]",
                    item.isCurrent ? "font-semibold text-foreground" : "text-foreground/85"
                  )}
                >
                  {pathLabel(path)}
                </span>
              <span className="block truncate text-xs text-muted-foreground">
                  {nodePreview(item.node)}
                </span>
              </span>
              {item.node.start_line > 0 &&
                item.node.end_line >= item.node.start_line && (
                  <span className="pt-0.5 text-[10px] text-muted-foreground">
                    L{item.node.start_line}-{item.node.end_line}
                  </span>
                )}
            </button>
          </div>

          {hasChildren && (
            <CollapsibleContent>
              <div className="space-y-0.5 border-l border-border/50 pl-1">
                {item.children.map((child) => renderNode(child, level + 1))}
              </div>
            </CollapsibleContent>
          )}
        </div>
      </Collapsible>
    );
  };

  return (
    <div className="flex h-full w-full min-w-0 flex-col rounded-lg border bg-card">
      <div className="shrink-0 space-y-2 border-b p-3">
        <div className="flex items-center gap-2">
          <GitBranch className="h-4 w-4 text-muted-foreground" />
          <p className="text-sm font-medium">Hierarchy Scope</p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge variant="outline" className="text-xs">
            {visibleNodeCount} nodes shown
          </Badge>
          <Badge variant="outline" className="text-xs">
            {scopedDescendantCount} descendants in scope
          </Badge>
        </div>
      </div>

      <ScrollArea className="h-full min-h-0 w-full">
        <div className="space-y-0.5 p-2">{visibleTree ? renderNode(visibleTree, 0) : null}</div>
      </ScrollArea>
    </div>
  );
}
