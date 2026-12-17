"""Coordinate-space transformations.

Spaces used in the project
--------------------------
* **screen / physical pixels** - what PyAutoGUI, MSS and UI Automation use once the process is
  DPI aware. The only space in which a click is ever performed.
* **image pixels** - pixels of the (possibly resized, possibly cropped) image sent to the model.
* **normalized_1000** - 0..1000 on each axis of that image (what we ask the model to return).
* **Qt logical pixels** - device-independent pixels used by Qt widgets (overlays);
  ``logical = physical / devicePixelRatio`` for the screen holding the point.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from ..models import Rect


class CoordinateSpace(str, Enum):
    NORMALIZED_1000 = "normalized_1000"
    IMAGE_PIXELS = "image_pixels"
    SCREEN_PIXELS = "screen_pixels"


class CoordinateError(ValueError):
    """A coordinate is invalid or outside the supported screen area."""


class UnsupportedMonitorError(CoordinateError):
    """The target lies outside the primary monitor (multi-monitor is not supported yet)."""


@dataclass(frozen=True)
class CoordinateMapper:
    """Maps an image (full screenshot, resized screenshot or crop) back to screen pixels.

    ``region`` is the screen rectangle (physical pixels) the image shows; the image may have
    been scaled to ``image_width x image_height``.
    """

    region: Rect
    image_width: int
    image_height: int

    def __post_init__(self) -> None:
        if self.image_width <= 0 or self.image_height <= 0:
            raise CoordinateError("image dimensions must be positive")
        if self.region.width <= 0 or self.region.height <= 0:
            raise CoordinateError("region must have a positive area")

    @property
    def scale_x(self) -> float:
        """Screen pixels per image pixel (horizontal)."""
        return self.region.width / self.image_width

    @property
    def scale_y(self) -> float:
        return self.region.height / self.image_height

    def _clamp(self, x: float, y: float) -> tuple[int, int]:
        sx = min(max(round(x), self.region.left), self.region.right - 1)
        sy = min(max(round(y), self.region.top), self.region.bottom - 1)
        return sx, sy

    def image_to_screen(self, x: float, y: float) -> tuple[int, int]:
        if not (-1 <= x <= self.image_width + 1 and -1 <= y <= self.image_height + 1):
            raise CoordinateError(f"image point ({x}, {y}) outside {self.image_width}x{self.image_height}")
        return self._clamp(self.region.left + x * self.scale_x, self.region.top + y * self.scale_y)

    def screen_to_image(self, x: float, y: float) -> tuple[float, float]:
        return ((x - self.region.left) / self.scale_x, (y - self.region.top) / self.scale_y)

    def normalized_to_screen(self, nx: float, ny: float) -> tuple[int, int]:
        if not (0 <= nx <= 1000 and 0 <= ny <= 1000):
            raise CoordinateError(f"normalized point ({nx}, {ny}) outside 0..1000")
        return self._clamp(
            self.region.left + nx / 1000 * self.region.width,
            self.region.top + ny / 1000 * self.region.height,
        )

    def screen_to_normalized(self, x: float, y: float) -> tuple[float, float]:
        return (
            (x - self.region.left) / self.region.width * 1000,
            (y - self.region.top) / self.region.height * 1000,
        )

    def to_screen(self, space: CoordinateSpace | str, x: float, y: float) -> tuple[int, int]:
        space = CoordinateSpace(space)
        if space is CoordinateSpace.NORMALIZED_1000:
            return self.normalized_to_screen(x, y)
        if space is CoordinateSpace.IMAGE_PIXELS:
            return self.image_to_screen(x, y)
        point = (round(x), round(y))
        if not self.region.contains(*point):
            raise CoordinateError(f"screen point {point} is outside the observed region")
        return point

    def rect_to_screen(
        self, space: CoordinateSpace | str, x1: float, y1: float, x2: float, y2: float
    ) -> Rect:
        left, top = self.to_screen(space, min(x1, x2), min(y1, y2))
        right, bottom = self.to_screen(space, max(x1, x2), max(y1, y2))
        return Rect(left=left, top=top, right=right + 1, bottom=bottom + 1)


def ensure_on_primary_monitor(point: tuple[int, int], screen: Rect) -> None:
    """Raise ``UnsupportedMonitorError`` rather than click at a wrong coordinate."""
    if not screen.contains(*point):
        raise UnsupportedMonitorError(
            f"Target {point} is outside the primary monitor {screen.as_tuple()}; "
            "only the primary monitor is supported in this release."
        )


def clamp_to_screen(x: int, y: int, screen: Rect, margin: int = 3) -> tuple[int, int]:
    """Keep ``margin`` pixels from the edges (avoids PyAutoGUI's top-left failsafe corner)."""
    return (
        min(max(x, screen.left + margin), screen.right - 1 - margin),
        min(max(y, screen.top + margin), screen.bottom - 1 - margin),
    )


def physical_to_logical(
    x: float,
    y: float,
    device_pixel_ratio: float,
    physical_origin: tuple[int, int] = (0, 0),
    logical_origin: tuple[int, int] = (0, 0),
) -> tuple[float, float]:
    """Physical screen pixels -> Qt logical pixels for the screen at ``logical_origin``."""
    if device_pixel_ratio <= 0:
        raise CoordinateError("device pixel ratio must be positive")
    return (
        logical_origin[0] + (x - physical_origin[0]) / device_pixel_ratio,
        logical_origin[1] + (y - physical_origin[1]) / device_pixel_ratio,
    )


def logical_to_physical(
    x: float,
    y: float,
    device_pixel_ratio: float,
    physical_origin: tuple[int, int] = (0, 0),
    logical_origin: tuple[int, int] = (0, 0),
) -> tuple[float, float]:
    if device_pixel_ratio <= 0:
        raise CoordinateError("device pixel ratio must be positive")
    return (
        physical_origin[0] + (x - logical_origin[0]) * device_pixel_ratio,
        physical_origin[1] + (y - logical_origin[1]) * device_pixel_ratio,
    )


def scaled_size(width: int, height: int, max_side: int) -> tuple[int, int]:
    """Size after shrinking so the longer side is at most ``max_side`` (never upscales)."""
    longest = max(width, height)
    if longest <= max_side:
        return width, height
    factor = max_side / longest
    return max(1, round(width * factor)), max(1, round(height * factor))
