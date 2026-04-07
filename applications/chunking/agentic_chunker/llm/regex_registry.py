from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

try:
    import greenery
    HAS_GREENERY = True
except ImportError:
    HAS_GREENERY = False


@dataclass
class RegexEquivalenceGroup:
    """A group of regex patterns that are equivalent after normalization."""
    canonical: str
    patterns: set[str] = field(default_factory=set)
    usage_count: int = 0


class RegexRegistry:
    """A greenery-based self-improving regex system that groups equivalent patterns."""

    def __init__(
        self,
        persistence_path: Path | None = None,
        promotion_threshold: int = 3,
        top_n: int = 10,
    ):
        self.persistence_path = persistence_path
        self.promotion_threshold = promotion_threshold
        self.top_n = top_n
        self._groups: dict[str, RegexEquivalenceGroup] = {}

        if self.persistence_path and self.persistence_path.exists():
            self.load()

    def _normalize(self, pattern: str) -> str:
        """Normalize a pattern by stripping anchors, flags, and simplifying syntax."""
        normalized = pattern

        # Strip leading ^ and trailing $
        if normalized.startswith("^"):
            normalized = normalized[1:]
        if normalized.endswith("$"):
            normalized = normalized[:-1]

        # Remove (?i) flags
        normalized = re.sub(r"\(\?i\)", "", normalized)

        # Replace (?: with (
        normalized = normalized.replace("(?:", "(")

        # Try greenery reduction if available
        if HAS_GREENERY:
            try:
                parsed = greenery.parse(normalized)
                reduced = parsed.reduce()
                return str(reduced)
            except Exception:
                # Fall back to raw normalized string if greenery fails
                pass

        return normalized

    def _group_key(self, pattern: str) -> str:
        """Compute the group key for a pattern."""
        normalized = self._normalize(pattern)

        if HAS_GREENERY:
            try:
                parsed = greenery.parse(normalized)
                reduced = parsed.reduce()
                return str(reduced)
            except Exception:
                # Fall back to normalized string if greenery fails
                pass

        return normalized

    def record_patterns(self, patterns: list[str]) -> None:
        """Record a list of patterns, grouping equivalent ones together."""
        for pattern in patterns:
            key = self._group_key(pattern)

            if key not in self._groups:
                self._groups[key] = RegexEquivalenceGroup(canonical=key)

            group = self._groups[key]
            group.patterns.add(pattern)
            group.usage_count += 1

        if self.persistence_path:
            self.save()

    def _representative(self, group: RegexEquivalenceGroup) -> str:
        """Return the shortest original pattern string in the group."""
        return min(group.patterns, key=len)

    def resolve_shorthand(self, pattern: str) -> str:
        """Resolve shorthand notation like [1], [2] to learned presets."""
        match = re.match(r"^\[(\d+)\]$", pattern)
        if match:
            number = int(match.group(1))
            presets = self.get_learned_presets()
            for preset in presets:
                if preset["number"] == number:
                    return preset["pattern"]
        return pattern

    def get_learned_presets(self) -> list[dict]:
        """Get the top N most-used pattern groups that meet the promotion threshold."""
        # Filter groups meeting the threshold
        qualified = [
            group for group in self._groups.values()
            if group.usage_count >= self.promotion_threshold
        ]

        # Sort by usage_count descending
        qualified.sort(key=lambda g: g.usage_count, reverse=True)

        # Take top N
        top_groups = qualified[:self.top_n]

        # Build result list
        result = []
        for i, group in enumerate(top_groups, start=1):
            result.append({
                "number": i,
                "pattern": self._representative(group),
                "usage_count": group.usage_count,
            })

        return result

    def save(self) -> None:
        """Save the registry to the persistence path."""
        if not self.persistence_path:
            return

        data = {
            "groups": [
                {
                    "canonical": group.canonical,
                    "patterns": list(group.patterns),
                    "usage_count": group.usage_count,
                }
                for group in self._groups.values()
            ]
        }

        self.persistence_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.persistence_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

    def load(self) -> None:
        """Load the registry from the persistence path."""
        if not self.persistence_path or not self.persistence_path.exists():
            return

        with open(self.persistence_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        self._groups = {}
        for group_data in data.get("groups", []):
            group = RegexEquivalenceGroup(
                canonical=group_data["canonical"],
                patterns=set(group_data["patterns"]),
                usage_count=group_data["usage_count"],
            )
            self._groups[group.canonical] = group
