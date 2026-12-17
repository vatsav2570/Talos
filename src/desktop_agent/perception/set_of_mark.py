"""Set-of-Mark prompting: numbered boxes drawn on the screenshot."""

from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

from ..models import UIElement
from .coordinates import CoordinateMapper

_COLORS = [(230, 57, 70), (29, 120, 220), (42, 157, 82), (230, 140, 20), (140, 60, 200), (0, 150, 170)]


def _font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    for name in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def select_marks(elements: list[UIElement], limit: int = 60) -> list[UIElement]:
    """Pick the elements worth drawing: enabled, reasonably sized, named or interactive."""
    marks = [e for e in elements if e.enabled and e.visible and e.bounds.width >= 6 and e.bounds.height >= 6]
    named_first = sorted(marks, key=lambda e: (not e.name, e.bounds.area > 400_000))
    return sorted(named_first[:limit], key=lambda e: e.element_id)


def annotate(
    image: Image.Image, elements: list[UIElement], mapper: CoordinateMapper, limit: int = 60
) -> tuple[Image.Image, list[UIElement]]:
    """Return a copy of ``image`` with numbered boxes plus the elements that were drawn.

    ``image`` must be the image that ``mapper`` describes (i.e. the one sent to the model).
    """
    canvas = image.convert("RGB").copy()
    draw = ImageDraw.Draw(canvas, "RGBA")
    font = _font(max(11, canvas.height // 70))
    drawn = select_marks(elements, limit)
    for element in drawn:
        x1, y1 = mapper.screen_to_image(element.bounds.left, element.bounds.top)
        x2, y2 = mapper.screen_to_image(element.bounds.right, element.bounds.bottom)
        color = _COLORS[element.element_id % len(_COLORS)]
        draw.rectangle([x1, y1, x2, y2], outline=color + (255,), width=2)
        label = str(element.element_id)
        tw = draw.textlength(label, font=font)
        th = font.size + 2 if hasattr(font, "size") else 12
        tag = [x1, max(0, y1 - th), x1 + tw + 6, max(th, y1)]
        draw.rectangle(tag, fill=color + (230,))
        draw.text((tag[0] + 3, tag[1]), label, fill=(255, 255, 255, 255), font=font)
    return canvas, drawn
