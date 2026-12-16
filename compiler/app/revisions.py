"""Slide-level revision operations keyed by slide_id (ENH-07 Phase 3)."""
from __future__ import annotations

import copy
import hashlib
import json
from typing import Any


SUPPORTED_OPERATIONS: frozenset[str] = frozenset(
    {"insert_after", "replace", "delete", "move", "set_theme"}
)


class RevisionError(ValueError):
    """Structured error raised when applying slide-level revision operations."""

    def __init__(self, code: str, message: str, *, suggestion: str = "") -> None:
        self.code = code
        self.message = message
        self.suggestion = suggestion
        super().__init__(message)


def compute_slide_hash(slide: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hex digest for a slide dictionary."""
    canonical = json.dumps(slide, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _find_slide_index(slides: list[dict[str, Any]], slide_id: str) -> int | None:
    for idx, slide in enumerate(slides):
        if isinstance(slide, dict) and str(slide.get("id", "")) == slide_id:
            return idx
    return None


def apply_slide_operations(
    base_ir: dict[str, Any],
    operations: list[dict[str, Any]],
) -> tuple[dict[str, Any], set[str]]:
    """Apply ordered slide-level operations to a deep copy of ``base_ir``.

    Supported operations:
    - ``insert_after``: ``{"op": "insert_after", "after_slide_id": "<id>" | None, "slide": {...}}``
    - ``replace``: ``{"op": "replace", "slide_id": "<id>", "slide": {...}}``
    - ``delete``: ``{"op": "delete", "slide_id": "<id>"}``
    - ``move``: ``{"op": "move", "slide_id": "<id>", "after_slide_id": "<id>" | None}`` (or ``"to_index": int``)
    - ``set_theme``: ``{"op": "set_theme", "theme": {...}}``

    Returns ``(revised_ir, touched_slide_ids)``.
    Raises ``RevisionError`` with code ``invalid-operation``, ``duplicate-operation``,
    or ``slide-not-found``.
    """
    if not isinstance(operations, list) or not operations:
        raise RevisionError(
            "invalid-operation",
            "operations must be a non-empty list of operation objects.",
            suggestion="Provide one or more operations (insert_after, replace, delete, move, set_theme).",
        )

    revised = copy.deepcopy(base_ir)
    slides = revised.get("slides")
    if not isinstance(slides, list):
        raise RevisionError("invalid-operation", "Base IR does not contain a slides list.")

    touched_slide_ids: set[str] = set()
    deleted_ids: set[str] = set()
    replaced_ids: set[str] = set()
    moved_ids: set[str] = set()
    inserted_ids: set[str] = set()
    theme_set = False

    for op_index, raw_op in enumerate(operations):
        if not isinstance(raw_op, dict):
            raise RevisionError(
                "invalid-operation",
                f"Operation at index {op_index} must be a JSON object.",
            )
        op_name = str(raw_op.get("op") or raw_op.get("operation") or "").strip()
        if op_name not in SUPPORTED_OPERATIONS:
            raise RevisionError(
                "invalid-operation",
                f"Unsupported operation '{op_name}' at index {op_index}.",
                suggestion=f"Use one of: {', '.join(sorted(SUPPORTED_OPERATIONS))}.",
            )

        if op_name == "set_theme":
            if theme_set:
                raise RevisionError(
                    "duplicate-operation",
                    "Duplicate set_theme operation in the same revision.",
                    suggestion="Combine all theme updates into a single set_theme operation.",
                )
            theme_patch = raw_op.get("theme")
            if not isinstance(theme_patch, dict) or not theme_patch:
                raise RevisionError(
                    "invalid-operation",
                    f"set_theme at index {op_index} requires a non-empty 'theme' object.",
                )
            current_theme = revised.get("theme")
            if not isinstance(current_theme, dict):
                current_theme = {}
                revised["theme"] = current_theme
            current_theme.update(copy.deepcopy(theme_patch))
            theme_set = True
            continue

        if op_name == "insert_after":
            slide_obj = raw_op.get("slide")
            if not isinstance(slide_obj, dict):
                raise RevisionError(
                    "invalid-operation",
                    f"insert_after at index {op_index} requires a 'slide' object.",
                )
            new_slide_id = str(slide_obj.get("id", "")).strip()
            if not new_slide_id:
                raise RevisionError(
                    "invalid-operation",
                    f"insert_after at index {op_index} requires slide.id.",
                )
            if new_slide_id in inserted_ids or _find_slide_index(slides, new_slide_id) is not None:
                raise RevisionError(
                    "duplicate-operation",
                    f"Slide ID '{new_slide_id}' already exists or was already inserted.",
                    suggestion="Choose a unique slide id for the inserted slide.",
                )
            after_id = raw_op.get("after_slide_id")
            if after_id is None and "slide_id" in raw_op:
                after_id = raw_op.get("slide_id")
            if after_id is None:
                slides.insert(0, copy.deepcopy(slide_obj))
            else:
                after_id_str = str(after_id).strip()
                target_idx = _find_slide_index(slides, after_id_str)
                if target_idx is None:
                    raise RevisionError(
                        "slide-not-found",
                        f"Target slide '{after_id_str}' for insert_after was not found.",
                        suggestion="Check existing slide IDs with get_presentation_ir.",
                    )
                slides.insert(target_idx + 1, copy.deepcopy(slide_obj))
            inserted_ids.add(new_slide_id)
            touched_slide_ids.add(new_slide_id)
            continue

        if op_name == "replace":
            slide_id = str(raw_op.get("slide_id", "")).strip()
            slide_obj = raw_op.get("slide")
            if not slide_id or not isinstance(slide_obj, dict):
                raise RevisionError(
                    "invalid-operation",
                    f"replace at index {op_index} requires 'slide_id' and a 'slide' object.",
                )
            if slide_id in replaced_ids or slide_id in deleted_ids:
                raise RevisionError(
                    "duplicate-operation",
                    f"Slide '{slide_id}' was already replaced or deleted in this revision.",
                    suggestion="Apply only one replace or delete operation per slide_id.",
                )
            target_idx = _find_slide_index(slides, slide_id)
            if target_idx is None:
                raise RevisionError(
                    "slide-not-found",
                    f"Slide '{slide_id}' for replace was not found.",
                    suggestion="Check existing slide IDs with get_presentation_ir.",
                )
            replacement = copy.deepcopy(slide_obj)
            replacement.setdefault("id", slide_id)
            if str(replacement["id"]) != slide_id:
                raise RevisionError(
                    "invalid-operation",
                    f"replace slide.id '{replacement['id']}' does not match slide_id '{slide_id}'.",
                    suggestion="Keep slide.id identical to slide_id when replacing a slide.",
                )
            slides[target_idx] = replacement
            replaced_ids.add(slide_id)
            touched_slide_ids.add(slide_id)
            continue

        if op_name == "delete":
            slide_id = str(raw_op.get("slide_id", "")).strip()
            if not slide_id:
                raise RevisionError(
                    "invalid-operation",
                    f"delete at index {op_index} requires 'slide_id'.",
                )
            if slide_id in deleted_ids or slide_id in replaced_ids:
                raise RevisionError(
                    "duplicate-operation",
                    f"Slide '{slide_id}' was already deleted or replaced in this revision.",
                    suggestion="Remove the duplicate operation for this slide_id.",
                )
            target_idx = _find_slide_index(slides, slide_id)
            if target_idx is None:
                raise RevisionError(
                    "slide-not-found",
                    f"Slide '{slide_id}' for delete was not found.",
                    suggestion="Check existing slide IDs with get_presentation_ir.",
                )
            slides.pop(target_idx)
            deleted_ids.add(slide_id)
            touched_slide_ids.add(slide_id)
            continue

        if op_name == "move":
            slide_id = str(raw_op.get("slide_id", "")).strip()
            if not slide_id:
                raise RevisionError(
                    "invalid-operation",
                    f"move at index {op_index} requires 'slide_id'.",
                )
            if slide_id in deleted_ids or slide_id in moved_ids:
                raise RevisionError(
                    "duplicate-operation",
                    f"Slide '{slide_id}' was already moved or deleted in this revision.",
                    suggestion="Move each slide at most once per revision.",
                )
            src_idx = _find_slide_index(slides, slide_id)
            if src_idx is None:
                raise RevisionError(
                    "slide-not-found",
                    f"Slide '{slide_id}' for move was not found.",
                    suggestion="Check existing slide IDs with get_presentation_ir.",
                )
            has_after = "after_slide_id" in raw_op
            has_index = "to_index" in raw_op
            if not has_after and not has_index:
                raise RevisionError(
                    "invalid-operation",
                    f"move at index {op_index} requires 'after_slide_id' or 'to_index'.",
                )
            moving_slide = slides.pop(src_idx)
            if has_after:
                after_id = raw_op.get("after_slide_id")
                if after_id is None:
                    slides.insert(0, moving_slide)
                else:
                    after_id_str = str(after_id).strip()
                    if after_id_str == slide_id:
                        raise RevisionError(
                            "invalid-operation",
                            f"Cannot move slide '{slide_id}' after itself.",
                        )
                    dest_idx = _find_slide_index(slides, after_id_str)
                    if dest_idx is None:
                        raise RevisionError(
                            "slide-not-found",
                            f"Target slide '{after_id_str}' for move was not found.",
                            suggestion="Check existing slide IDs with get_presentation_ir.",
                        )
                    slides.insert(dest_idx + 1, moving_slide)
            else:
                to_index = raw_op.get("to_index")
                if isinstance(to_index, bool) or not isinstance(to_index, int) or to_index < 0 or to_index > len(slides):
                    raise RevisionError(
                        "invalid-operation",
                        f"move to_index '{to_index}' is out of range [0, {len(slides)}].",
                    )
                slides.insert(to_index, moving_slide)
            moved_ids.add(slide_id)
            touched_slide_ids.add(slide_id)

    presentation = revised.get("presentation")
    if isinstance(presentation, dict):
        presentation["slide_count"] = len(slides)

    return revised, touched_slide_ids


__all__ = ["RevisionError", "SUPPORTED_OPERATIONS", "apply_slide_operations", "compute_slide_hash"]
