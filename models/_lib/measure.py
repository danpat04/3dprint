"""형상을 숫자로 요약하는 헬퍼.

    from models._lib.measure import measure, format_summary
    print(format_summary(measure(part)))

- `measure(shape)`       build123d 형상 (Part / Solid / Compound / 빌더 / 형상 리스트)
- `measure_mesh(mesh)`   STL 경로 또는 trimesh 객체
- `format_summary(d)`    위 결과를 사람이 읽는 한두 줄로

결과는 그대로 JSON 으로 쓸 수 있는 float/int/bool/list 뿐이다. 계산하지 못한 항목은
예외를 던지지 않고 None 이 된다. 단위는 mm, mm², mm³.

build123d 버전 비교(`regress.py`)의 기준이기도 하므로 공개 API 만 쓴다.
"""

from __future__ import annotations

import math
from pathlib import Path


def _try(fn):
    """fn() 의 값. 실패하거나 유한한 수가 아니면 None."""
    try:
        value = fn()
    except Exception:
        return None
    flat = value if isinstance(value, list) else [value]
    if any(isinstance(v, float) and not math.isfinite(v) for v in flat):
        return None
    return value


def _xyz(v) -> list[float]:
    return [float(v.X), float(v.Y), float(v.Z)]


def _as_shape(obj):
    """빌더와 형상 리스트를 하나의 형상으로 푼다."""
    from build123d import Compound

    for attr in ("part", "sketch", "line"):   # BuildPart / BuildSketch / BuildLine
        if hasattr(obj, attr) and not hasattr(obj, "wrapped"):
            return getattr(obj, attr)
    if isinstance(obj, (list, tuple)):
        return Compound(list(obj))
    return obj


def measure(shape) -> dict:
    """build123d 형상의 부피·겉넓이·경계 상자·무게중심·위상 개수·유효성."""
    from build123d import CenterOf

    s = _try(lambda: _as_shape(shape))

    def is_valid():
        v = s.is_valid
        return bool(v() if callable(v) else v)

    bb = _try(lambda: s.bounding_box())
    return {
        "type": "shape",
        "volume": _try(lambda: float(s.volume)),
        "area": _try(lambda: float(s.area)),
        "bbox_min": _try(lambda: _xyz(bb.min)),
        "bbox_max": _try(lambda: _xyz(bb.max)),
        "bbox_size": _try(lambda: _xyz(bb.size)),
        "center": _try(lambda: _xyz(s.center(CenterOf.MASS))),
        "solids": _try(lambda: len(s.solids())),
        "faces": _try(lambda: len(s.faces())),
        "edges": _try(lambda: len(s.edges())),
        "vertices": _try(lambda: len(s.vertices())),
        "is_valid": _try(is_valid),
    }


def measure_mesh(path_or_trimesh) -> dict:
    """메시의 부피·겉넓이·경계 상자·삼각형 수·수밀 여부·떨어진 덩어리 수."""
    def load():
        if isinstance(path_or_trimesh, (str, Path)):
            import trimesh

            return trimesh.load(str(path_or_trimesh), force="mesh")
        return path_or_trimesh

    m = _try(load)
    return {
        "type": "mesh",
        "volume": _try(lambda: float(m.volume)),
        "area": _try(lambda: float(m.area)),
        "bbox_min": _try(lambda: [float(v) for v in m.bounds[0]]),
        "bbox_max": _try(lambda: [float(v) for v in m.bounds[1]]),
        "bbox_size": _try(lambda: [float(v) for v in m.extents]),
        "triangles": _try(lambda: len(m.faces)),
        "is_watertight": _try(lambda: bool(m.is_watertight)),
        "bodies": _try(lambda: int(m.body_count)),
    }


def format_summary(d: dict) -> str:
    def num(v, digits=2):
        return "?" if v is None else f"{v:,.{digits}f}"

    def vec(v):
        return "?" if v is None else " x ".join(f"{c:.2f}" for c in v)

    def cnt(v):
        return "?" if v is None else f"{v:,}"

    def yes(v, good, bad):
        return "?" if v is None else (good if v else bad)

    z = "?" if d.get("bbox_min") is None else f"{d['bbox_min'][2]:.2f}"
    head = (f"size {vec(d.get('bbox_size'))} mm (z min {z}), "
            f"volume {num(d.get('volume'))} mm3, area {num(d.get('area'))} mm2")
    if d.get("type") == "mesh":
        tail = (f"triangles {cnt(d.get('triangles'))}, bodies {cnt(d.get('bodies'))}, "
                + yes(d.get("is_watertight"), "watertight", "NOT WATERTIGHT"))
    else:
        tail = (f"solids {cnt(d.get('solids'))}, faces {cnt(d.get('faces'))}, "
                f"edges {cnt(d.get('edges'))}, vertices {cnt(d.get('vertices'))}, "
                + yes(d.get("is_valid"), "valid", "INVALID"))
    return f"{head}\n{tail}"
