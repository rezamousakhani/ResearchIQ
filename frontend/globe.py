"""Abstract digital globe: a static SVG generated with the standard library only.

An orthographic lattice of dots, a faint graticule and a few bright nodes joined
by lifted arcs. No continents, no geodata, no animation, no dependencies.
"""

from __future__ import annotations

import base64
import math
from functools import lru_cache

_CENTER, _RADIUS = 350, 320
_LON_SHIFT, _TILT = 25, math.radians(22)
_NODES = ((40, -74), (51, 0), (35, 139), (-23, -46), (1, 103), (30, 31), (-34, 151), (19, 73))
_ARCS = ((0, 1), (1, 5), (5, 7), (7, 4), (4, 2), (0, 3), (2, 6))

Vec = tuple[float, float, float]


def _vector(lat: float, lon: float) -> Vec:
    a, b = math.radians(lat), math.radians(lon + _LON_SHIFT)
    x, y, z = math.cos(a) * math.sin(b), math.sin(a), math.cos(a) * math.cos(b)
    return (
        x,
        y * math.cos(_TILT) - z * math.sin(_TILT),
        y * math.sin(_TILT) + z * math.cos(_TILT),
    )


def _point(v: Vec) -> tuple[float, float]:
    return _CENTER + _RADIUS * v[0], _CENTER - _RADIUS * v[1]


def _path(vectors: list[Vec]) -> str:
    d, pen = "", False
    for v in vectors:
        if v[2] > 0.02:
            x, y = _point(v)
            d += f"{'L' if pen else 'M'}{x:.0f} {y:.0f}"
            pen = True
        else:
            pen = False
    return d


def _arc(a: Vec, b: Vec) -> list[Vec]:
    omega = math.acos(max(-1.0, min(1.0, sum(i * j for i, j in zip(a, b, strict=True)))))
    points = []
    for step in range(25):
        t = step / 24
        lift = 1 + 0.16 * math.sin(math.pi * t)
        points.append(tuple(
            (math.sin((1 - t) * omega) * i + math.sin(t * omega) * j) / math.sin(omega) * lift
            for i, j in zip(a, b, strict=True)
        ))
    return points  # type: ignore[return-value]


@lru_cache(maxsize=1)
def globe_svg() -> str:
    graticule = "".join(
        _path([_vector(lat, lon) for lon in range(-180, 181, 5)]) for lat in range(-60, 61, 20)
    ) + "".join(
        _path([_vector(lat, lon) for lat in range(-90, 91, 5)]) for lon in range(0, 360, 20)
    )
    dots = ["", "", ""]
    for lat in range(-80, 81, 9):
        for lon in range(0, 360, 9):
            v = _vector(lat, lon)
            if v[2] > 0.05:
                x, y = _point(v)
                bucket = 0 if v[2] > 0.66 else 1 if v[2] > 0.33 else 2
                dots[bucket] += f"M{x:.0f} {y:.0f}h0"
    vectors = [_vector(lat, lon) for lat, lon in _NODES]
    arcs = "".join(_path(_arc(vectors[a], vectors[b])) for a, b in _ARCS)
    nodes = ""
    for v in vectors:
        if v[2] > 0.05:
            x, y = _point(v)
            nodes += (
                f'<circle cx="{x:.0f}" cy="{y:.0f}" r="3.2" fill="#22D3EE"/>'
                f'<circle cx="{x:.0f}" cy="{y:.0f}" r="8" fill="none" '
                'stroke="#22D3EE" stroke-opacity=".35"/>'
            )
    dot = 'stroke="#22D3EE" stroke-linecap="round"'
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 700 700">'
        f'<circle cx="350" cy="350" r="{_RADIUS}" fill="none" stroke="#22D3EE" stroke-opacity=".2"/>'
        f'<path d="{graticule}" fill="none" stroke="#22D3EE" stroke-opacity=".09"/>'
        f'<path d="{dots[0]}" {dot} stroke-opacity=".5" stroke-width="2.6"/>'
        f'<path d="{dots[1]}" {dot} stroke-opacity=".3" stroke-width="2.3"/>'
        f'<path d="{dots[2]}" {dot} stroke-opacity=".14" stroke-width="2"/>'
        f'<path d="{arcs}" fill="none" stroke="#67E8F9" stroke-opacity=".55" stroke-width="1.2"/>'
        f"{nodes}</svg>"
    )


@lru_cache(maxsize=1)
def globe_data_uri() -> str:
    encoded = base64.b64encode(globe_svg().encode("ascii")).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"
