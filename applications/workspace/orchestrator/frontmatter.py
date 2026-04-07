"""Frontmatter parsing, rendering, and validation for skill/memory files."""

import os

import yaml
from dataclasses import dataclass, field


@dataclass
class Frontmatter:
    name: str = ""
    description: str = ""
    tags: list[str] = field(default_factory=list)


def parse_frontmatter(content: str) -> tuple[Frontmatter | None, str, bool]:
    """Parse YAML frontmatter from markdown.

    Returns (frontmatter, body, found).
    """
    content = content.lstrip("\n\r")
    if not content.startswith("---"):
        return None, content, False

    end = content.find("\n---", 3)
    if end == -1:
        return None, content, False

    yaml_str = content[3:end].strip()
    body = content[end + 4:].lstrip("\n")

    try:
        data = yaml.safe_load(yaml_str) or {}
    except yaml.YAMLError:
        return None, content, False

    fm = Frontmatter(
        name=data.get("name", ""),
        description=data.get("description", ""),
        tags=data.get("tags", []),
    )
    return fm, body, True


def render_frontmatter(fm: Frontmatter, body: str) -> str:
    """Render frontmatter + body back to markdown string."""
    data = {"name": fm.name, "description": fm.description, "tags": fm.tags}
    yaml_str = yaml.dump(data, default_flow_style=False, allow_unicode=True).strip()
    result = f"---\n{yaml_str}\n---\n"
    if body:
        result += "\n" + body
    return result


def validate_item(path: str, content: str, item_type: str) -> list[str]:
    """Validate a skill/memory file. Returns list of error strings (empty = valid)."""
    errors = []

    fm, body, found = parse_frontmatter(content)
    if not found:
        errors.append("Missing frontmatter block")
        return errors

    if not fm.name:
        errors.append("Frontmatter missing 'name'")
    else:
        # Check name matches filename (without extension)
        basename = os.path.splitext(os.path.basename(path))[0]
        if fm.name != basename:
            errors.append(f"Frontmatter name '{fm.name}' does not match filename '{basename}'")

    if not fm.description:
        errors.append("Frontmatter missing 'description'")

    if not isinstance(fm.tags, list):
        errors.append("Frontmatter 'tags' must be a list")

    if item_type == "memory" and len(body) > 500:
        errors.append(f"Memory body is {len(body)} chars (recommend < 500)")

    return errors
