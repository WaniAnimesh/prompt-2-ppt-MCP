"""Deterministic Presentation IR diffing by slide_id and field (ENH-07 Phase 2)."""
from __future__ import annotations

from typing import Any


def _diff_mapping(old: Any, new: Any) -> list[str]:
    old_map = old if isinstance(old, dict) else {}
    new_map = new if isinstance(new, dict) else {}
    changed: list[str] = []
    for key in sorted(set(old_map.keys()) | set(new_map.keys())):
        if old_map.get(key) != new_map.get(key):
            changed.append(str(key))
    return changed


def diff_presentations(from_ir: dict[str, Any], to_ir: dict[str, Any]) -> dict[str, Any]:
    """Compare two canonical Presentation IR dicts by slide_id and changed fields.

    Returns added, removed, changed, and unchanged slide IDs along with
    presentation-level and theme-level changed fields.
    """
    from_slides = from_ir.get("slides") if isinstance(from_ir, dict) else []
    to_slides = to_ir.get("slides") if isinstance(to_ir, dict) else []
    if not isinstance(from_slides, list):
        from_slides = []
    if not isinstance(to_slides, list):
        to_slides = []

    from_by_id: dict[str, tuple[int, dict[str, Any]]] = {}
    for idx, slide in enumerate(from_slides):
        if isinstance(slide, dict) and slide.get("id") is not None:
            from_by_id[str(slide["id"])] = (idx, slide)

    to_by_id: dict[str, tuple[int, dict[str, Any]]] = {}
    for idx, slide in enumerate(to_slides):
        if isinstance(slide, dict) and slide.get("id") is not None:
            to_by_id[str(slide["id"])] = (idx, slide)

    added: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    unchanged: list[str] = []

    for idx, slide in enumerate(to_slides):
        if not isinstance(slide, dict) or slide.get("id") is None:
            continue
        slide_id = str(slide["id"])
        if slide_id not in from_by_id:
            added.append(
                {
                    "slide_id": slide_id,
                    "index": idx,
                    "type": slide.get("type"),
                    "title": slide.get("title"),
                }
            )
            continue

        old_idx, old_slide = from_by_id[slide_id]
        changed_fields = _diff_mapping(old_slide, slide)
        moved = old_idx != idx
        if changed_fields or moved:
            changed.append(
                {
                    "slide_id": slide_id,
                    "from_index": old_idx,
                    "to_index": idx,
                    "moved": moved,
                    "changed_fields": changed_fields,
                }
            )
        else:
            unchanged.append(slide_id)

    for idx, slide in enumerate(from_slides):
        if not isinstance(slide, dict) or slide.get("id") is None:
            continue
        slide_id = str(slide["id"])
        if slide_id not in to_by_id:
            removed.append(
                {
                    "slide_id": slide_id,
                    "index": idx,
                    "type": slide.get("type"),
                    "title": slide.get("title"),
                }
            )

    presentation_changed = _diff_mapping(
        from_ir.get("presentation") if isinstance(from_ir, dict) else {},
        to_ir.get("presentation") if isinstance(to_ir, dict) else {},
    )
    theme_changed = _diff_mapping(
        from_ir.get("theme") if isinstance(from_ir, dict) else {},
        to_ir.get("theme") if isinstance(to_ir, dict) else {},
    )
    sources_changed = _diff_mapping(
        from_ir.get("sources") if isinstance(from_ir, dict) else {},
        to_ir.get("sources") if isinstance(to_ir, dict) else {},
    )

    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged": unchanged,
        "presentation_changed_fields": presentation_changed,
        "theme_changed_fields": theme_changed,
        "sources_changed_keys": sources_changed,
        "summary": {
            "added_count": len(added),
            "removed_count": len(removed),
            "changed_count": len(changed),
            "unchanged_count": len(unchanged),
        },
    }


__all__ = ["diff_presentations"]
