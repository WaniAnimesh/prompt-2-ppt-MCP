"""Shared model-deviation and malformed-input fixtures.

Preserved from the legacy AWS validation tests and extended with Appendix A
probe P18 cases so the MCP validator is continuously tested against real
LLM output deviations.
"""

from __future__ import annotations

import copy
from typing import Any


def _minimal_valid_deck() -> dict[str, Any]:
    return {
        "presentation": {
            "title": "Signals",
            "audience": "Engineers",
            "slide_count": 2,
        },
        "slides": [
            {"id": "s1", "type": "title", "title": "Signals"},
            {"id": "s2", "type": "summary", "title": "Summary", "bullets": ["Key point"]},
        ],
        "sources": {},
    }


# ---------------------------------------------------------------------------
# AWS-era model deviation fixtures (extracted from legacy tests/test_system.py)
# ---------------------------------------------------------------------------

DEVIATION_THEME_STRING_AND_CONTENT_STRING: dict[str, Any] = {
    "presentation": {"title": "Cloud Computing", "slide_count": 12},
    "theme": "TechBlue",
    "slides": [
        {"id": 1, "type": "title", "title": "Cloud Computing", "content": "An introduction"},
        {"id": 2, "type": "concept", "title": "Deploy an app", "content": "A short example"},
        {"id": 3, "type": "summary", "title": "Summary", "content": "Review the deployment decision"},
    ],
    "sources": {},
}

DEVIATION_NESTED_COLUMN_ALIASES: dict[str, Any] = {
    "presentation": {"title": "Signals", "audience": "Engineers", "slide_count": 3},
    "slides": [
        {"id": "s1", "type": "title", "title": "Signals"},
        {
            "id": "s2",
            "type": "two_column",
            "title": "Compare",
            "columns": [
                {"title": "Time", "content": "Amplitude over time"},
                {"title": "Frequency", "content": ["Magnitude", "Phase"]},
            ],
        },
        {"id": "s3", "type": "summary", "title": "Summary", "bullets": ["Use both views"]},
    ],
    "sources": {},
}

DEVIATION_CHART_LIBRARY_ALIASES: dict[str, Any] = {
    "presentation": {"title": "Metrics", "audience": "Engineers", "slide_count": 3},
    "slides": [
        {"id": "s1", "type": "title", "title": "Metrics"},
        {
            "id": "s2",
            "type": "chart",
            "title": "Illustrative trend",
            "chart": {
                "type": "bar",
                "labels": ["A", "B"],
                "datasets": [{"label": "Synthetic score", "data": [1, 2]}],
            },
            "notes": "Synthetic values for explanation only.",
        },
        {"id": "s3", "type": "summary", "title": "Summary", "bullets": ["Interpret provenance"]},
    ],
    "sources": {},
}

DEVIATION_RENDER_EMPTY_SLIDES: list[dict[str, Any]] = [
    {"id": "s2", "type": "comparison", "title": "Empty comparison"},
    {"id": "s2", "type": "exercise", "title": "Empty exercise", "content": ["Wrong field"]},
    {"id": "s2", "type": "summary", "title": "Empty summary"},
    {"id": "s2", "type": "worked_example", "title": "No answer", "problem": "Solve", "steps": ["Work"]},
]

DEVIATION_NONCANONICAL_NESTED_CONTENT: dict[str, Any] = {
    "presentation": {"title": "Test", "audience": "Students", "slide_count": 2},
    "slides": [
        {"id": "s1", "type": "title", "title": "Test"},
        {"id": "s2", "type": "concept", "title": "Broken", "content": ["Not an object"]},
    ],
    "sources": {},
}

DEVIATION_INVALID_SINGLE_STEP_PROCESS: dict[str, Any] = {
    "presentation": {"title": "Process Test", "audience": "Students", "slide_count": 2},
    "slides": [
        {"id": "s1", "type": "title", "title": "Process Test"},
        {"id": "s2", "type": "process", "title": "Steps", "steps": ["Only one step"]},
    ],
    "sources": {},
}


# ---------------------------------------------------------------------------
# Probe P18: 13+ malformed and unusual inputs (zero unhandled exceptions)
# ---------------------------------------------------------------------------

def p18_malformed_inputs() -> list[tuple[str, Any]]:
    """Return named malformed/unusual payloads covering Appendix A probe P18."""
    cases: list[tuple[str, Any]] = []

    # 1. Theme as string
    d1 = _minimal_valid_deck()
    d1["theme"] = "TechBlue"
    cases.append(("theme_as_string", d1))

    # 2. slide_count as string "2"
    d2 = _minimal_valid_deck()
    d2["presentation"]["slide_count"] = "2"
    cases.append(("slide_count_as_string", d2))

    # 3. Slide ID with a space
    d3 = _minimal_valid_deck()
    d3["slides"][0]["id"] = "slide 1"
    cases.append(("slide_id_with_space", d3))

    # 4. NaN chart value
    d4 = {
        "presentation": {"title": "Charts", "audience": "Students", "slide_count": 2},
        "slides": [
            {"id": "s1", "type": "title", "title": "Charts"},
            {
                "id": "s2",
                "type": "chart",
                "title": "Loss",
                "chart": {
                    "type": "line",
                    "categories": ["A", "B"],
                    "series": [{"name": "Loss", "values": [1.0, float("nan")]}],
                },
            },
        ],
        "sources": {},
    }
    cases.append(("nan_chart_value", d4))

    # 5. Inf chart value
    d5 = copy.deepcopy(d4)
    d5["slides"][1]["chart"]["series"][0]["values"] = [1.0, float("inf")]
    cases.append(("inf_chart_value", d5))

    # 6. Top-level payload is not a dict
    cases.append(("payload_not_a_dict", ["not", "a", "dict"]))

    # 7. presentation field is not a dict
    d7 = _minimal_valid_deck()
    d7["presentation"] = "Just a title string"
    cases.append(("presentation_not_a_dict", d7))

    # 8. slides field is not a list
    d8 = _minimal_valid_deck()
    d8["slides"] = {"s1": {"type": "title", "title": "Oops"}}
    cases.append(("slides_not_a_list", d8))

    # 9. Slide entry is not a dict
    d9 = _minimal_valid_deck()
    d9["slides"][1] = "Not a slide object"
    cases.append(("slide_item_not_a_dict", d9))

    # 10. Bullets provided as a string instead of list
    d10 = _minimal_valid_deck()
    d10["slides"][1]["bullets"] = "Single string bullet"
    cases.append(("bullets_as_string", d10))

    # 11. Sources provided as a list instead of dict
    d11 = _minimal_valid_deck()
    d11["sources"] = ["Source A", "Source B"]
    cases.append(("sources_as_list", d11))

    # 12. Unsupported aspect ratio
    d12 = _minimal_valid_deck()
    d12["theme"] = {"aspect_ratio": "21:9"}
    cases.append(("unsupported_aspect_ratio", d12))

    # 13. Non-canonical nested content (string list instead of block dicts)
    cases.append(("noncanonical_nested_content", copy.deepcopy(DEVIATION_NONCANONICAL_NESTED_CONTENT)))

    # 14. Combined AWS-era deviations (theme string + int ids + string content)
    cases.append(("aws_era_combined_deviations", copy.deepcopy(DEVIATION_THEME_STRING_AND_CONTENT_STRING)))

    # 15. Chart library aliases (Chart.js style)
    cases.append(("chart_library_aliases", copy.deepcopy(DEVIATION_CHART_LIBRARY_ALIASES)))

    # 16. Nested column aliases
    cases.append(("nested_column_aliases", copy.deepcopy(DEVIATION_NESTED_COLUMN_ALIASES)))

    return cases
