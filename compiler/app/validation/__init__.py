from __future__ import annotations

from dataclasses import dataclass

from ..models import PresentationSpec


@dataclass(frozen=True)
class ValidationIssue:
    severity: str
    code: str
    message: str
    slide_id: str | None = None

    def to_dict(self) -> dict:
        return {"severity": self.severity, "code": self.code,
                "message": self.message, "slide_id": self.slide_id}


def validate_content(spec: PresentationSpec) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if spec.slides[0].type != "title":
        issues.append(ValidationIssue("warning", "opening-not-title", "The first slide is not a title slide."))
    if spec.slides[-1].type not in {"summary", "exercise"}:
        issues.append(ValidationIssue("warning", "weak-close", "End with a summary or application slide."))
    for slide in spec.slides:
        if len(slide.title) > 72:
            issues.append(ValidationIssue("warning", "long-title", "Title may wrap.", slide.id))
        if len(slide.bullets) > 6:
            issues.append(ValidationIssue("warning", "dense-bullets", "More than six bullets.", slide.id))
        if slide.type == "equation_explanation" and not slide.equations:
            issues.append(ValidationIssue("error", "missing-equation", "No equation supplied.", slide.id))
        if slide.type == "chart" and not slide.chart:
            issues.append(ValidationIssue("error", "missing-chart", "No chart data supplied.", slide.id))
        if slide.type == "process" and len(slide.steps) < 2:
            issues.append(ValidationIssue("error", "missing-steps", "At least two steps are required.", slide.id))
        if slide.type == "worked_example" and (not slide.problem or not slide.steps):
            issues.append(ValidationIssue("error", "incomplete-example", "Problem and steps are required.", slide.id))
    return issues


def validate_geometry(presentation) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    width, height = presentation.slide_width, presentation.slide_height
    for number, slide in enumerate(presentation.slides, 1):
        for shape in slide.shapes:
            if shape.left < 0 or shape.top < 0 or shape.left + shape.width > width or shape.top + shape.height > height:
                issues.append(ValidationIssue("error", "off-canvas",
                    f"Shape {shape.shape_id} extends beyond the slide canvas.", f"slide_{number:03d}"))
    return issues


__all__ = ["ValidationIssue", "validate_content", "validate_geometry"]
