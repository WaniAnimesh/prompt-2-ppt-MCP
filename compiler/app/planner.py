from __future__ import annotations

from typing import Any

from .models import PresentationSpec


def plan_lecture(topic: str, audience: str, slide_count: int = 10, instructions: str = "") -> PresentationSpec:
    """Create a deterministic, editable teaching scaffold for the legacy local web app (S2).

    In the current MCP workflow, the connected LLM authors Presentation IR directly.
    This legacy local planner intentionally avoids inventing factual claims; it gives
    authors a coherent structure to edit.
    """
    topic, audience = topic.strip(), audience.strip()
    if not topic or not audience:
        raise ValueError("topic and audience are required")
    if not 6 <= int(slide_count) <= 30:
        raise ValueError("slide_count must be between 6 and 30")

    slides: list[dict[str, Any]] = [
        {"id": "slide_001", "type": "title", "title": topic,
         "subtitle": f"A structured introduction for {audience}"},
        {"id": "slide_002", "type": "concept", "title": f"Why {topic} deserves attention",
         "subtitle": "Connect the subject to a problem learners already recognize.",
         "content": [{"type": "paragraph", "text": f"{topic} becomes easier to learn when we begin with the problem it helps us understand or solve."}],
         "bullets": ["Name the motivating problem", "Show what success looks like", "Surface the learner's first intuition"]},
        {"id": "slide_003", "type": "bullets", "title": "What you should be able to do",
         "bullets": [f"Explain the central idea of {topic} in your own words",
                     "Recognize the main components and how they relate",
                     "Apply the idea to a guided example", "Check an answer and explain the reasoning"]},
        {"id": "slide_004", "type": "two_column", "title": "Build intuition before adding formal detail",
         "columns": [
             {"heading": "Intuitive view", "bullets": ["Start from a familiar situation", "Identify the change or relationship", "Predict what should happen"]},
             {"heading": "Formal view", "bullets": ["Define the important terms", "State the governing rule", "Connect each symbol to meaning"]},
         ]},
        {"id": "slide_005", "type": "process", "title": f"A practical way to reason about {topic}",
         "steps": ["Observe", "Represent", "Reason", "Test", "Explain"]},
        {"id": "slide_006", "type": "worked_example", "title": "Work through one case from start to finish",
         "problem": f"Choose a representative {topic} problem from your course material.",
         "steps": ["List what is known and what must be found", "Select the relevant idea or rule", "Carry out the reasoning one step at a time", "Check whether the result is sensible"],
         "answer": "Replace with the verified result"},
        {"id": "slide_007", "type": "comparison", "title": "Distinguish the idea from a common alternative",
         "columns": [
             {"heading": topic, "bullets": ["When it applies", "What it assumes", "What result it produces"]},
             {"heading": "Related approach", "bullets": ["When it applies", "How its assumptions differ", "How to choose between them"]},
         ]},
        {"id": "slide_008", "type": "exercise", "title": "Try the reasoning yourself",
         "prompt": f"Apply the same sequence to a new {topic} example. Be ready to justify each step.",
         "bullets": ["What is given?", "Which idea applies?", "How will you check the result?"]},
        {"id": "slide_009", "type": "concept", "title": "Use mistakes as diagnostic clues",
         "subtitle": "A wrong result often reveals exactly which concept needs attention.",
         "content": [{"type": "paragraph", "text": "Check definitions, assumptions, units, signs, and the connection between each reasoning step."}]},
        {"id": "slide_010", "type": "summary", "title": "Carry the method into the next problem",
         "bullets": [f"Explain the purpose of {topic}", "Move from intuition to a formal representation",
                     "Apply the reasoning in a worked case", "Verify the result and communicate why it makes sense"]},
    ]

    while len(slides) < slide_count:
        insertion = len(slides) - 1
        number = insertion + 1
        slides.insert(insertion, {
            "id": f"slide_extra_{number:03d}", "type": "bullets",
            "title": f"Deepen one important part of {topic}",
            "bullets": ["State the idea precisely", "Connect it to the previous section",
                        "Add a verified example from the course", "Ask learners to predict the next step"],
        })
    slides = slides[:slide_count]
    if slides[-1]["type"] != "summary":
        slides[-1] = {
            "id": f"slide_{slide_count:03d}", "type": "summary", "title": "Carry the method into the next problem",
            "bullets": [f"Explain the purpose of {topic}", "Use the core reasoning sequence",
                        "Apply it to a new case", "Check and explain the result"],
        }
    for index, slide in enumerate(slides, 1):
        slide["id"] = f"slide_{index:03d}"
    if instructions.strip():
        slides[0]["notes"] = f"Author requirements: {instructions.strip()}"
    return PresentationSpec.from_dict({
        "presentation": {"title": topic, "audience": audience, "slide_count": len(slides), "language": "English"},
        "theme": {"aspect_ratio": "16:9"}, "slides": slides, "sources": {},
    })
