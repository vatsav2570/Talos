"""Shared, serialisable data models (geometry, UI elements, windows)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Rect(BaseModel):
    """Axis-aligned rectangle in *physical screen pixels* (right/bottom exclusive)."""

    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    @property
    def area(self) -> int:
        return self.width * self.height

    @property
    def center(self) -> tuple[int, int]:
        return (self.left + self.width // 2, self.top + self.height // 2)

    def contains(self, x: float, y: float) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom

    def intersection(self, other: Rect) -> Rect | None:
        left, top = max(self.left, other.left), max(self.top, other.top)
        right, bottom = min(self.right, other.right), min(self.bottom, other.bottom)
        if right <= left or bottom <= top:
            return None
        return Rect(left=left, top=top, right=right, bottom=bottom)

    def intersects(self, other: Rect) -> bool:
        return self.intersection(other) is not None

    def iou(self, other: Rect) -> float:
        inter = self.intersection(other)
        if inter is None:
            return 0.0
        union = self.area + other.area - inter.area
        return inter.area / union if union else 0.0

    def inflate(self, pixels: int) -> Rect:
        return Rect(
            left=self.left - pixels,
            top=self.top - pixels,
            right=self.right + pixels,
            bottom=self.bottom + pixels,
        )

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.left, self.top, self.right, self.bottom)

    @classmethod
    def from_xywh(cls, x: int, y: int, w: int, h: int) -> Rect:
        return cls(left=x, top=y, right=x + w, bottom=y + h)


class UIElement(BaseModel):
    """A control discovered through UI Automation, OmniParser or vision."""

    element_id: int
    name: str = ""
    control_type: str = "Unknown"
    automation_id: str = ""
    bounds: Rect
    enabled: bool = True
    visible: bool = True
    patterns: list[str] = Field(default_factory=list)
    window_handle: int = 0
    parent: str | None = None
    value: str | None = None
    is_password: bool = False
    source: Literal["uia", "omniparser", "vision"] = "uia"

    def label(self) -> str:
        """Compact one-line description used in LLM prompts."""
        bits = [f"[{self.element_id}]", self.control_type]
        if self.name:
            bits.append(f'"{self.name[:80]}"')
        if self.automation_id:
            bits.append(f"id={self.automation_id[:40]}")
        if self.value:
            bits.append(f'value="{self.value[:60]}"')
        if not self.enabled:
            bits.append("(disabled)")
        b = self.bounds
        bits.append(f"@({b.left},{b.top},{b.right},{b.bottom})")
        return " ".join(bits)


class WindowInfo(BaseModel):
    hwnd: int
    title: str = ""
    process_name: str = ""
    pid: int = 0
    bounds: Rect | None = None
    minimized: bool = False
    foreground: bool = False
    class_name: str = ""

    def short(self) -> str:
        proc = f" [{self.process_name}]" if self.process_name else ""
        return f"{self.title or '(untitled)'}{proc}"
