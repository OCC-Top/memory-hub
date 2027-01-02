"""Unit tests for hub.relations Markdown relation parser and editor."""

import pytest

from hub.relations import add_relation_line, parse_relations, remove_relation_line


SAMPLE_NOTE = """---
title: Source Note
type: note
---

# Source Note

Here is body text.

```markdown
- links_to [[Ignored In Code Fence]]
```
"""


def test_parse_ignores_frontmatter_and_code_fences():
    rels = parse_relations(SAMPLE_NOTE)
    assert rels == []


def test_add_relation_creates_section_and_deduplicates():
    updated, added = add_relation_line(SAMPLE_NOTE, "links_to", "Target Note", "same topic")
    assert added is True
    assert "## Relations" in updated
    assert "- links_to [[Target Note]] (same topic)" in updated

    # Duplicate (case-insensitive) is skipped
    again, added_again = add_relation_line(updated, "links_to", "target note")
    assert added_again is False
    assert again == updated


def test_add_relation_appends_inside_existing_relations_section():
    note = """---
title: Demo
---

## Relations

- links_to [[First]]

## Appendix

Keep this section below.
"""
    updated, added = add_relation_line(note, "relates_to", "Second")
    assert added is True
    assert updated.index("- relates_to [[Second]]") < updated.index("## Appendix")
    rels = parse_relations(updated)
    assert [(r["relation_type"], r["target"]) for r in rels] == [
        ("links_to", "First"),
        ("relates_to", "Second"),
    ]


def test_remove_relation_deletes_only_matching_line():
    note = """---
title: Demo
---

## Relations

- links_to [[Alpha]]
- relates_to [[Beta]] (context)
"""
    updated, removed = remove_relation_line(note, "links_to", "Alpha")
    assert removed is True
    assert "Alpha" not in updated
    assert "- relates_to [[Beta]] (context)" in updated

    _, removed_again = remove_relation_line(updated, "links_to", "Alpha")
    assert removed_again is False


def test_invalid_relation_type_raises():
    with pytest.raises(ValueError):
        add_relation_line(SAMPLE_NOTE, "Bad Type!", "Target")
