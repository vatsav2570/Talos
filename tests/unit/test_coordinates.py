import pytest

from desktop_agent.models import Rect
from desktop_agent.perception.coordinates import (
    CoordinateError,
    CoordinateMapper,
    UnsupportedMonitorError,
    clamp_to_screen,
    ensure_on_primary_monitor,
    logical_to_physical,
    physical_to_logical,
    scaled_size,
)

SCREEN = Rect(left=0, top=0, right=2560, bottom=1440)


def test_normalized_to_screen_full_frame():
    m = CoordinateMapper(SCREEN, 1280, 720)
    assert m.normalized_to_screen(0, 0) == (0, 0)
    assert m.normalized_to_screen(500, 500) == (1280, 720)
    assert m.normalized_to_screen(1000, 1000) == (2559, 1439)  # clamped inside the screen


def test_resized_screenshot_maps_back_to_physical_pixels():
    # model saw a 1280x720 downscale of a 2560x1440 screen
    m = CoordinateMapper(SCREEN, 1280, 720)
    assert m.scale_x == 2.0 and m.scale_y == 2.0
    assert m.image_to_screen(100, 50) == (200, 100)
    assert m.screen_to_image(200, 100) == (100, 50)


def test_cropped_region_mapping_uses_region_origin():
    region = Rect(left=500, top=300, right=1500, bottom=900)  # 1000x600 crop, sent at 500x300
    m = CoordinateMapper(region, 500, 300)
    assert m.image_to_screen(0, 0) == (500, 300)
    assert m.image_to_screen(250, 150) == (1000, 600)
    assert m.normalized_to_screen(500, 500) == (1000, 600)
    nx, ny = m.screen_to_normalized(1000, 600)
    assert (round(nx), round(ny)) == (500, 500)


def test_round_trip_is_stable():
    m = CoordinateMapper(Rect(left=100, top=50, right=1380, bottom=770), 640, 360)
    for x, y in [(10, 10), (320, 180), (600, 300)]:
        assert m.image_to_screen(*m.screen_to_image(*m.image_to_screen(x, y))) == m.image_to_screen(x, y)


@pytest.mark.parametrize("nx,ny", [(-1, 10), (10, 1001), (2000, 2000)])
def test_invalid_normalized_coordinates_rejected(nx, ny):
    with pytest.raises(CoordinateError):
        CoordinateMapper(SCREEN, 100, 100).normalized_to_screen(nx, ny)


def test_screen_pixels_outside_region_rejected():
    with pytest.raises(CoordinateError):
        CoordinateMapper(SCREEN, 100, 100).to_screen("screen_pixels", 3000, 10)


def test_unsupported_monitor_stops_gracefully():
    with pytest.raises(UnsupportedMonitorError):
        ensure_on_primary_monitor((2600, 100), SCREEN)
    with pytest.raises(UnsupportedMonitorError):
        ensure_on_primary_monitor((-5, 100), SCREEN)


def test_clamp_keeps_away_from_failsafe_corner():
    assert clamp_to_screen(0, 0, SCREEN) == (3, 3)
    assert clamp_to_screen(5000, 5000, SCREEN) == (2556, 1436)


@pytest.mark.parametrize("dpr", [1.0, 1.25, 1.5, 2.0, 3.0])
def test_high_dpi_physical_logical_round_trip(dpr):
    lx, ly = physical_to_logical(1500, 900, dpr)
    assert (lx, ly) == (1500 / dpr, 900 / dpr)
    assert logical_to_physical(lx, ly, dpr) == pytest.approx((1500, 900))


def test_dpi_with_screen_origin_offsets():
    lx, ly = physical_to_logical(2000, 100, 2.0, physical_origin=(1920, 0), logical_origin=(960, 0))
    assert (lx, ly) == (1000.0, 50.0)


def test_scaled_size_never_upscales():
    assert scaled_size(800, 600, 1568) == (800, 600)
    assert scaled_size(3840, 2160, 1568) == (1568, 882)


def test_mapper_rejects_degenerate_input():
    with pytest.raises(CoordinateError):
        CoordinateMapper(SCREEN, 0, 10)
