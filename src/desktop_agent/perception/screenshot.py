"""Screen capture (MSS) and the observation service."""

from __future__ import annotations

import ctypes
import itertools
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from typing import Protocol

from PIL import Image

from ..models import Rect, WindowInfo
from ..utils.logging import get_logger
from .coordinates import CoordinateMapper, scaled_size
from .image_utils import dhash, encode_data_uri

log = get_logger("screenshot")


class ScreenCapturer(Protocol):
    def screen_rect(self) -> Rect: ...
    def grab(self, region: Rect | None = None) -> Image.Image: ...


class MSSCapturer:
    """Primary-monitor capture with MSS.

    A fresh ``mss`` instance is created per grab: MSS handles are thread-bound and the agent
    captures from a worker thread.
    """

    def __init__(self) -> None:
        import mss

        self._mss = mss

    def _primary_monitor(self, sct) -> dict:
        monitors = sct.monitors[1:]
        for monitor in monitors:
            if monitor["left"] == 0 and monitor["top"] == 0:  # the primary monitor owns the origin
                return monitor
        return monitors[0]

    def screen_rect(self) -> Rect:
        with self._mss.mss() as sct:
            m = self._primary_monitor(sct)
            return Rect(
                left=m["left"], top=m["top"], right=m["left"] + m["width"], bottom=m["top"] + m["height"]
            )

    def grab(self, region: Rect | None = None) -> Image.Image:
        with self._mss.mss() as sct:
            monitor = self._primary_monitor(sct)
            if region is None:
                box = monitor
            else:
                screen = Rect(
                    left=monitor["left"],
                    top=monitor["top"],
                    right=monitor["left"] + monitor["width"],
                    bottom=monitor["top"] + monitor["height"],
                )
                clipped = region.intersection(screen)
                if clipped is None:
                    raise ValueError("capture region is outside the primary monitor")
                box = {
                    "left": clipped.left,
                    "top": clipped.top,
                    "width": clipped.width,
                    "height": clipped.height,
                }
            shot = sct.grab(box)
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def cursor_position() -> tuple[int, int]:
    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    pt = POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


@dataclass
class Observation:
    """One capture of the screen (or a region of it) plus the metadata needed to act on it."""

    observation_id: str
    timestamp: float
    image: Image.Image = field(repr=False)  # physical pixels of ``region``
    region: Rect  # screen rectangle shown in ``image``
    screen: Rect  # whole primary monitor
    cursor: tuple[int, int]
    active_window: WindowInfo | None
    image_hash: int
    kind: str = "screen"  # screen | window | region
    elements: list = field(default_factory=list)  # filled by the UI discovery step

    @property
    def age(self) -> float:
        return time.time() - self.timestamp

    def mapper(self, max_side: int | None = None) -> CoordinateMapper:
        w, h = self.image.size
        if max_side:
            w, h = scaled_size(w, h, max_side)
        return CoordinateMapper(region=self.region, image_width=w, image_height=h)

    def model_image(self, max_side: int) -> tuple[Image.Image, CoordinateMapper]:
        """Image as sent to the model plus the mapper from *that* image back to screen pixels."""
        size = scaled_size(*self.image.size, max_side)
        img = self.image if size == self.image.size else self.image.resize(size, Image.Resampling.LANCZOS)
        return img, CoordinateMapper(region=self.region, image_width=size[0], image_height=size[1])

    def data_uri(self, max_side: int, fmt: str = "JPEG") -> str:
        img, _ = self.model_image(max_side)
        return encode_data_uri(img, fmt=fmt)


class ObservationStore:
    """Bounded in-memory store: screenshots are never persisted unless debugging is enabled."""

    def __init__(self, capacity: int = 8) -> None:
        self._items: OrderedDict[str, Observation] = OrderedDict()
        self._capacity = capacity
        self._lock = threading.Lock()
        self.latest_id: str | None = None

    def add(self, obs: Observation) -> None:
        with self._lock:
            self._items[obs.observation_id] = obs
            self.latest_id = obs.observation_id
            while len(self._items) > self._capacity:
                self._items.popitem(last=False)

    def get(self, observation_id: str | None) -> Observation | None:
        with self._lock:
            return self._items.get(observation_id) if observation_id else None

    def latest(self) -> Observation | None:
        return self.get(self.latest_id)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self.latest_id = None


CaptureGuardFactory = Callable[[], AbstractContextManager]


class ScreenObservationService:
    """Captures observations; hides this application's overlays while doing so."""

    def __init__(
        self,
        capturer: ScreenCapturer,
        windows,
        cursor_provider: Callable[[], tuple[int, int]],
        store: ObservationStore | None = None,
        capture_guard: CaptureGuardFactory | None = None,
    ) -> None:
        self.capturer = capturer
        self.windows = windows
        self.cursor_provider = cursor_provider
        self.store = store or ObservationStore()
        self.capture_guard = capture_guard or nullcontext
        self._counter = itertools.count(1)
        self.last_capture_ms = 0.0

    def screen_rect(self) -> Rect:
        return self.capturer.screen_rect()

    def _next_id(self) -> str:
        return f"obs_{next(self._counter):04d}"

    def capture(self, region: Rect | None = None, kind: str = "screen") -> Observation:
        started = time.perf_counter()
        screen = self.capturer.screen_rect()
        target = region.intersection(screen) if region else screen
        if target is None:
            raise ValueError("requested region is outside the primary monitor")
        with self.capture_guard():
            image = self.capturer.grab(None if target == screen else target)
        obs = Observation(
            observation_id=self._next_id(),
            timestamp=time.time(),
            image=image,
            region=target,
            screen=screen,
            cursor=self.cursor_provider(),
            active_window=self.windows.active_window(),
            image_hash=dhash(image),
            kind="screen" if target == screen else (kind if kind != "screen" else "region"),
        )
        self.store.add(obs)
        self.last_capture_ms = (time.perf_counter() - started) * 1000
        log.debug("captured %s %s in %.0f ms", obs.observation_id, obs.kind, self.last_capture_ms)
        return obs

    def capture_screen(self) -> Observation:
        return self.capture()

    def capture_active_window(self) -> Observation:
        window = self.windows.active_window()
        if window is None or window.bounds is None or window.minimized:
            return self.capture()
        return self.capture(window.bounds, kind="window")
