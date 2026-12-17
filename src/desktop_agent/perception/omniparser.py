"""Optional Microsoft OmniParser integration (visual GUI element detection).

OmniParser is NOT required. Enable it with ``ENABLE_OMNIPARSER=true`` and ``OMNIPARSER_PATH``
pointing at a clone of https://github.com/microsoft/OmniParser whose weights have been
downloaded (see docs/setup.md). It adds ``source="omniparser"`` elements for controls that UI
Automation cannot see (custom-drawn UIs, games, remote desktops).

The adapter targets the ``util.utils`` API of the OmniParser repository
(``get_yolo_model``, ``get_caption_model_processor``, ``check_ocr_box``, ``get_som_labeled_img``).
It has not been exercised against a real installation in this repository's test environment;
``check_compatibility`` reports precisely what is missing.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from PIL import Image

from ..models import Rect, UIElement
from ..utils.logging import get_logger

log = get_logger("omniparser")


class OmniParserUnavailable(RuntimeError):
    pass


def check_compatibility(path: str) -> list[str]:
    """Return a list of problems (empty means the installation looks usable)."""
    problems: list[str] = []
    root = Path(path) if path else None
    if root is None or not root.is_dir():
        return ["OMNIPARSER_PATH does not point at a directory"]
    if not (root / "util" / "utils.py").exists():
        problems.append("util/utils.py not found - is this an OmniParser checkout?")
    if not (root / "weights" / "icon_detect").exists():
        problems.append("weights/icon_detect missing - download the OmniParser weights")
    if not (root / "weights" / "icon_caption_florence").exists():
        problems.append("weights/icon_caption_florence missing - download the caption model")
    for module in ("torch", "ultralytics", "easyocr"):
        try:
            __import__(module)
        except ImportError:
            problems.append(
                f"python package '{module}' is not installed (pip install -r requirements-vision.txt)"
            )
    return problems


class OmniParserProvider:
    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self._loaded = False
        self._som_model = None
        self._caption = None

    def is_available(self) -> bool:
        return not check_compatibility(str(self.path))

    def _load(self) -> None:
        if self._loaded:
            return
        problems = check_compatibility(str(self.path))
        if problems:
            raise OmniParserUnavailable("; ".join(problems))
        sys.path.insert(0, str(self.path))
        try:
            from util.utils import get_caption_model_processor, get_yolo_model  # type: ignore

            self._som_model = get_yolo_model(
                model_path=str(self.path / "weights" / "icon_detect" / "model.pt")
            )
            self._caption = get_caption_model_processor(
                model_name="florence2",
                model_name_or_path=str(self.path / "weights" / "icon_caption_florence"),
            )
        except Exception as exc:  # noqa: BLE001
            raise OmniParserUnavailable(f"failed to load OmniParser models: {exc}") from exc
        self._loaded = True

    def detect(self, image: Image.Image, region: Rect, start_id: int = 1000) -> list[UIElement]:
        """Detect interactive elements in ``image`` (which shows screen ``region``)."""
        self._load()
        from util.utils import check_ocr_box, get_som_labeled_img  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "frame.png"
            image.convert("RGB").save(path)
            (text, ocr_bbox), _ = check_ocr_box(
                str(path),
                display_img=False,
                output_bb_format="xyxy",
                goal_filtering=None,
                easyocr_args={"paragraph": False, "text_threshold": 0.9},
                use_paddleocr=False,
            )
            _, _, parsed = get_som_labeled_img(
                str(path),
                self._som_model,
                BOX_TRESHOLD=0.05,
                output_coord_in_ratio=True,
                ocr_bbox=ocr_bbox,
                draw_bbox_config={"text_scale": 0.8, "text_thickness": 2, "text_padding": 3, "thickness": 3},
                caption_model_processor=self._caption,
                ocr_text=text,
                use_local_semantics=True,
                iou_threshold=0.7,
                scale_img=False,
                batch_size=64,
            )
        elements: list[UIElement] = []
        for i, item in enumerate(parsed):
            if not item.get("interactivity", False):
                continue
            x1, y1, x2, y2 = item["bbox"]  # ratios of the image
            bounds = Rect(
                left=region.left + int(x1 * region.width),
                top=region.top + int(y1 * region.height),
                right=region.left + int(x2 * region.width),
                bottom=region.top + int(y2 * region.height),
            )
            if bounds.width < 4 or bounds.height < 4:
                continue
            elements.append(
                UIElement(
                    element_id=start_id + i,
                    name=str(item.get("content", ""))[:120],
                    control_type="Button" if item.get("type") == "icon" else "Text",
                    bounds=bounds,
                    source="omniparser",
                )
            )
        return elements


def merge_with_uia(
    uia: list[UIElement], detected: list[UIElement], iou_threshold: float = 0.5
) -> list[UIElement]:
    """Add OmniParser elements that do not overlap an existing UI Automation element."""
    merged = list(uia)
    next_id = max((e.element_id for e in uia), default=0) + 1
    for candidate in detected:
        if any(candidate.bounds.iou(existing.bounds) >= iou_threshold for existing in uia):
            continue
        merged.append(candidate.model_copy(update={"element_id": next_id}))
        next_id += 1
    return merged
