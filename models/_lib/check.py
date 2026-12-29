"""PNG 로는 못 보는 것을 숫자와 단면으로 확인하는 헬퍼.

    from models._lib.check import Checks, audit_file, audit_shape, clearance, interference
    from models._lib.check import render_section, section

- `clearance(a, b)`                     두 파트의 최소 간격, 떨어짐/닿음/겹침
- `interference(a, b)`                  겹친 부피와 그 위치
- `section(shape, axis, at)`            단면적과 단면의 경계 상자
- `render_section(shape, axis, at, png)` 그 평면에서 자른 그림
- `audit_shape(shape)` / `audit_file(path)`  출력 전 점검 (유효성, 솔리드 수, 수밀, 바닥 z)
- `expect(...)` / `Checks`              acceptance criteria 를 PASS/FAIL 로

형상 인자는 Part / Solid / Compound / 빌더 / 형상 리스트를 모두 받는다. 단위는 mm, mm², mm³.
넘겨받은 형상은 바꾸지 않는다 (메시를 만들 때는 사본을 쓴다. 원본에 테셀레이션이 남으면 그 뒤의
export_stl 결과가 달라질 수 있다).

실제 문제가 되는 경우들(감싸인 솔리드의 거리, 구멍 난 단면의 넓이, 면 사이 이음매가 벌어져 보이는
메시)은 build123d-mcp (https://github.com/pzfreo/build123d-mcp, Apache-2.0) 의 measure / validate
를 참고했다. 코드는 새로 썼다.
"""

from __future__ import annotations

import copy
import math
import tempfile
from pathlib import Path

from models._lib.measure import _as_shape, _xyz

TOUCH = 1e-6                 # 이보다 가까우면 닿은 것 (mm)
MIN_OVERLAP = 1e-6           # 이보다 작은 겹침은 면이 맞닿은 것의 수치 오차 (mm³)
BED_TOL = 0.01               # 바닥이 z=0 에 있다고 볼 오차 (mm)
MAX_FACES = 1500             # 면이 이보다 많으면 메시 점검을 건너뛴다 (OCC 호출은 중간에 못 끊는다)
MAX_TRIANGLES = 400_000
MAX_STL_BYTES = 60_000_000   # 약 120 만 삼각형

_RENDER_SIZE = (1024, 768)
# glTF 의 색은 선형 공간이라, 아래 sRGB 값을 _linear 로 바꿔 넣는다
_CUT_COLORS = [(220, 70, 50), (50, 110, 200), (60, 160, 80), (230, 160, 40),
               (140, 80, 180), (40, 160, 170), (200, 90, 140), (120, 100, 70)]
_BODY_COLOR = (190, 192, 196)


def _linear(rgb) -> list[int]:
    return [round(255 * (c / 255) ** 2.2) for c in rgb] + [255]


def _parts(shape) -> list:
    """솔리드들. 솔리드가 없으면 (면, 셸) 형상 그대로 하나."""
    s = _as_shape(shape)
    if s is None:
        raise ValueError("형상이 비어 있다")
    return list(s.solids()) or [s]


def _bounds(shape) -> tuple[list[float], list[float]]:
    bb = shape.bounding_box()
    return _xyz(bb.min), _xyz(bb.max)


def _union_bounds(bounds) -> tuple[list[float], list[float]]:
    los, his = zip(*bounds)
    return [min(c) for c in zip(*los)], [max(c) for c in zip(*his)]


def _box_gap(a, b) -> float:
    """두 경계 상자의 거리 (겹치면 0). 실제 거리의 하한이다."""
    return math.sqrt(sum(max(0.0, bl - ah, al - bh) ** 2
                         for al, ah, bl, bh in zip(a[0], a[1], b[0], b[1])))


# ---------------------------------------------------------------- 두 파트 사이

def clearance(a, b) -> dict:
    """두 형상의 최소 거리와 그 지점.

    status: "apart" 떨어짐 / "touching" 닿음 / "interpenetrating" 겹침 (한쪽이 다른 쪽 속에 파묻힌
    경우 포함) / "unknown" 닿아 있는데 겹침 계산이 실패함 (error 에 이유).
    """
    # 솔리드끼리 잰다. Compound 로 재면 속에 파묻힌 솔리드가 "표면까지 4mm 떨어짐" 으로 나온다
    pa = [(s, _bounds(s)) for s in _parts(a)]
    pb = [(s, _bounds(s)) for s in _parts(b)]
    pairs = sorted(((_box_gap(ba, bb), i, j) for i, (_, ba) in enumerate(pa) for j, (_, bb) in enumerate(pb)))
    best = (math.inf, None, None)
    for lower, i, j in pairs:
        if lower >= best[0]:
            break
        d, p, q = pa[i][0].distance_to_with_closest_points(pb[j][0])
        if d < best[0]:
            best = (float(d), _xyz(p), _xyz(q))
    result = {"status": "apart", "distance": best[0], "point_a": best[1], "point_b": best[2],
              "overlap_volume": 0.0, "error": None}
    if best[0] <= TOUCH:
        hit = interference(a, b)
        result.update(distance=0.0, overlap_volume=hit["volume"], error=hit["error"])
        result["status"] = ("interpenetrating" if hit["volume"] else
                            "unknown" if hit["error"] else "touching")
    return result


def interference(a, b) -> dict:
    """겹친 부피와 그 경계 상자. 겹치지 않으면 volume 0, bbox None.

    regions 는 겹친 덩어리마다의 부피와 경계 상자 (큰 것부터). 불린이 실패하면 예외 대신 error 에
    이유가 들어가고, 그때 volume 은 계산된 데까지의 값이라 믿으면 안 된다.
    """
    result = {"volume": 0.0, "bbox_min": None, "bbox_max": None, "bbox_size": None,
              "regions": [], "error": None}
    errors = []
    try:
        pa = [(s, _bounds(s)) for s in _parts(a)]
        pb = [(s, _bounds(s)) for s in _parts(b)]
    except Exception as e:
        return {**result, "error": f"{type(e).__name__}: {e}"}
    for sa, ba in pa:
        for sb, bb in pb:
            if _box_gap(ba, bb) > TOUCH:
                continue
            try:
                regions, error = _common(sa, sb)
            except Exception as e:
                regions, error = [], f"{type(e).__name__}: {e}"
            result["regions"] += regions
            if error:
                errors.append(error)
    if result["regions"]:
        result["regions"].sort(key=lambda r: -r["volume"])
        lo, hi = _union_bounds([(r["bbox_min"], r["bbox_max"]) for r in result["regions"]])
        result.update(volume=sum(r["volume"] for r in result["regions"]), bbox_min=lo, bbox_max=hi,
                      bbox_size=[h - l for l, h in zip(lo, hi)])
    result["error"] = "; ".join(dict.fromkeys(errors)) or None
    return result


def _common(sa, sb) -> tuple[list[dict], str | None]:
    if not (sa.solids() and sb.solids()):
        return [], "솔리드가 아니어서 겹친 부피를 잴 수 없다"
    regions = []
    for common in sa.intersect(sb) or []:
        for solid in common.solids():
            volume = abs(float(solid.volume))
            if volume > MIN_OVERLAP:
                lo, hi = _bounds(solid)
                regions.append({"volume": volume, "bbox_min": lo, "bbox_max": hi})
    total, limit = sum(r["volume"] for r in regions), min(abs(sa.volume), abs(sb.volume))
    if total > limit * (1 + 1e-4):
        return regions, f"불린 결과가 이상하다 (겹침 {total:.4f} > 작은 쪽 부피 {limit:.4f})"
    # OCC 불린은 실패해도 조용히 빈 결과를 줄 때가 있다. 꼭짓점이 상대 속에 있으면 비었을 리 없다
    if not regions:
        for inner, outer in ((sa, sb), (sb, sa)):
            if any(outer.is_inside(v.center()) and min(sh.distance_to(v) for sh in outer.shells()) > 1e-3
                   for v in inner.vertices()[:200]):
                return regions, "불린 결과는 비었는데 한쪽 꼭짓점이 다른 쪽 속에 있다"
    return regions, None


# ---------------------------------------------------------------- 단면

def _plane(axis: str, at: float):
    from build123d import Plane

    axis = axis.upper()
    if axis not in ("X", "Y", "Z"):
        raise ValueError(f"axis 는 X, Y, Z 중 하나: {axis!r}")
    k = "XYZ".index(axis)
    unit = tuple(float(i == k) for i in range(3))
    return k, Plane(origin=tuple(at * u for u in unit), z_dir=unit)


def _on_plane(face, k: int, at: float) -> bool:
    lo, hi = _bounds(face)
    return abs(lo[k] - at) < 1e-5 and abs(hi[k] - at) < 1e-5


def section(shape, axis: str, at: float) -> dict:
    """축에 수직인 평면(axis = at)으로 자른 단면의 넓이와 경계 상자. 구멍과 빈 속은 빠진다.

    평면이 형상을 지나지 않으면 area 0, bbox None. 평면이 형상의 면과 정확히 겹치면 어느 쪽 단면인지
    정해지지 않으므로 on_face 가 True 가 된다 — 0.01 쯤 옮겨서 다시 잰다.
    """
    from build123d import Face, Plane

    k, plane = _plane(axis, at)
    solids = _as_shape(shape).solids()
    if not solids:
        raise ValueError("솔리드가 없어 단면을 낼 수 없다")
    area, bounds, on_face, regions = 0.0, [], False, 0
    for solid in solids:
        lo, hi = _bounds(solid)
        if not lo[k] - 1e-6 <= at <= hi[k] + 1e-6:
            continue
        mid = [(l + h) / 2 for l, h in zip(lo, hi)]
        mid[k] = at
        size = 2 * math.dist(lo, hi) + 1
        cutter = Face.make_rect(size, size, Plane(origin=tuple(mid), z_dir=plane.z_dir))
        for piece in cutter.intersect(solid) or []:
            for face in piece.faces():
                area += abs(float(face.area))
                bounds.append(_bounds(face))
                regions += 1
        on_face = on_face or any(_on_plane(f, k, at) for f in solid.faces())
    lo, hi = _union_bounds(bounds) if bounds else (None, None)
    return {"axis": axis.upper(), "at": float(at), "area": area, "regions": regions,
            "bbox_min": lo, "bbox_max": hi,
            "bbox_size": [h - l for l, h in zip(lo, hi)] if bounds else None, "on_face": on_face}


def render_section(shape, axis: str, at: float, out_png) -> Path:
    """axis = at 평면에서 잘라, 잘린 면을 정면으로 보는 PNG 를 만든다.

    보는 방향은 iter 의 네 방향과 같다: X 는 side(+X 에서), Y 는 front(-Y 에서), Z 는 top(위에서).
    잘린 면은 솔리드마다 다른 색, 그 뒤로 보이는 나머지는 회색.
    """
    import f3d
    import trimesh
    from build123d import Keep

    k, plane = _plane(axis, at)
    side = -1 if k == 1 else 1                       # 카메라가 있는 쪽 = 잘라 버리는 쪽
    keep = Keep.TOP if side < 0 else Keep.BOTTOM
    solids = _as_shape(shape).solids()
    if not solids:
        raise ValueError("솔리드가 없어 단면을 낼 수 없다")
    lo, hi = _union_bounds([_bounds(s) for s in solids])
    if not lo[k] < at < hi[k]:
        raise ValueError(f"{axis.upper()}={at:g} 평면이 형상을 지나지 않는다 ({lo[k]:.2f} ~ {hi[k]:.2f})")
    tol = min(0.1, max(0.005, math.dist(lo, hi) * 5e-4))

    scene, cut_any = trimesh.Scene(), False
    for i, solid in enumerate(solids):
        slo, shi = _bounds(solid)
        if (slo[k] if side > 0 else -shi[k]) >= side * at:
            continue                                 # 통째로 잘려 나가는 솔리드
        pieces = [copy.deepcopy(solid)]              # 자르지 않은 면은 원본과 공유되므로 사본에서
        if slo[k] < at < shi[k]:
            half = pieces[0].split(plane, keep=keep)
            pieces = half if isinstance(half, (list, tuple)) else [half]
        for face in (f for p in pieces if p is not None for f in p.faces()):
            cut = _on_plane(face, k, at)
            cut_any = cut_any or cut
            verts, tris = face.tessellate(tol, 0.2)
            mesh = trimesh.Trimesh([_xyz(v) for v in verts], tris, process=False)
            mesh.visual = trimesh.visual.TextureVisuals(material=trimesh.visual.material.PBRMaterial(
                baseColorFactor=_linear(_CUT_COLORS[i % len(_CUT_COLORS)] if cut else _BODY_COLOR),
                metallicFactor=0.0, roughnessFactor=0.7, doubleSided=True))
            scene.add_geometry(mesh)
    if not cut_any:
        raise RuntimeError(f"{axis.upper()}={at:g} 에서 잘린 면을 만들지 못했다")

    out_png = Path(out_png)
    with tempfile.TemporaryDirectory(prefix="section_") as tmp:
        glb = Path(tmp) / "section.glb"
        scene.export(str(glb))
        f3d.Engine.autoload_plugins()
        engine = f3d.Engine.create(offscreen=True)
        engine.window.size = _RENDER_SIZE
        engine.options["scene.up_direction"] = "+Z"
        engine.options["render.effect.ambient_occlusion"] = True
        engine.options["render.effect.antialiasing.enable"] = True
        engine.options["render.light.intensity"] = 2.0
        engine.scene.add(str(glb))
        cam = engine.window.camera
        cam.focal_point = (0.0, 0.0, 0.0)
        cam.position = tuple(float(side) if i == k else 0.0 for i in range(3))
        cam.view_up = (0, 1, 0) if k == 2 else (0, 0, 1)
        cam.reset_to_bounds(0.9)
        engine.window.render_to_image().save(str(out_png))
    return out_png


# ---------------------------------------------------------------- 출력 전 점검

def _mesh_stats(verts, tris, welds) -> dict:
    """삼각형 뭉치의 열린 모서리, 셋 이상이 공유하는 모서리, 덩어리와 밀폐된 빈 속의 수.

    면마다 따로 만들어진 메시라 같은 점이 미세하게 어긋날 수 있다. welds 의 간격으로 점점 넓게
    붙여 보고 가장 깨끗한 결과를 쓴다.
    """
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    verts, tris = np.asarray(verts, float), np.asarray(tris, np.int64).reshape(-1, 3)
    best = None
    for weld in welds:
        _, first, inv = np.unique(np.round(verts / weld).astype(np.int64), axis=0,
                                  return_index=True, return_inverse=True)
        t = inv.reshape(-1)[tris]
        t = t[(t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])]
        edges = np.sort(t[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
        _, counts = np.unique(edges[:, 0] * (len(first) + 1) + edges[:, 1], return_counts=True)
        stats = (int((counts == 1).sum()), int((counts > 2).sum()))
        if best is None or stats < best[0]:
            best = (stats, t, verts[first])
        if stats == (0, 0):
            break
    (open_edges, nonmanifold), t, v = best
    if not len(t):
        return {"triangles": 0, "open_edges": 0, "nonmanifold_edges": 0, "bodies": 0, "voids": 0}
    graph = coo_matrix((np.ones(2 * len(t)), (t[:, [0, 1]].ravel(), t[:, [1, 2]].ravel())), (len(v),) * 2)
    _, label = connected_components(graph, directed=False)
    signed = np.einsum("ij,ij->i", v[t[:, 0]], np.cross(v[t[:, 1]], v[t[:, 2]])) / 6
    used, comp = np.unique(label[t[:, 0]], return_inverse=True)
    volumes = np.bincount(comp.reshape(-1), signed)
    if volumes.sum() < 0:                            # 통째로 뒤집힌 메시
        volumes = -volumes
    # 안쪽을 향한 껍질 = 밀폐된 빈 속. 열린 메시에서는 부호를 믿을 수 없으니 전부 덩어리로 센다
    voids = 0 if open_edges else int((volumes < 0).sum())
    return {"triangles": int(len(tris)), "open_edges": open_edges, "nonmanifold_edges": nonmanifold,
            "bodies": len(used) - voids, "voids": voids}


def _shape_mesh_stats(parts, diagonal: float) -> dict:
    """솔리드마다 따로 본다 (맞닿은 솔리드끼리 모서리를 공유해도 결함이 아니다)."""
    total = {"triangles": 0, "open_edges": 0, "nonmanifold_edges": 0, "bodies": 0, "voids": 0}
    base = min(0.1, max(0.005, diagonal * 1e-3))
    for part in parts:
        best = None
        # 멀쩡한 곡면도 거친 메시에서는 이음매가 벌어져 보일 때가 있다. 한 번이라도 닫히면 닫힌 것
        for tol, angle in ((base, 0.3), (base / 4, 0.15)):
            verts, tris = copy.deepcopy(part).tessellate(tol, angle)
            if len(tris) > MAX_TRIANGLES:
                raise OverflowError(f"triangles > {MAX_TRIANGLES:,}")
            stats = _mesh_stats([_xyz(v) for v in verts], tris, (1e-6, 1e-5, 1e-4, 1e-3))
            key = (stats["open_edges"], stats["nonmanifold_edges"])
            if best is None or key < best[0]:
                best = (key, stats)
            if key == (0, 0):
                break
        for name in total:
            total[name] += best[1][name]
    return total


def _audit_result(kind: str, bounds, build_volume, expect_solids, **found) -> dict:
    lo, hi = bounds
    size = [h - l for l, h in zip(lo, hi)]
    d = {"type": kind, "brep_valid": None, "solids": None, "mesh_check": "ok",
         "watertight": None, "manifold": None, "triangles": None, "open_edges": None,
         "nonmanifold_edges": None, "bodies": None, "voids": None,
         "bbox_size": size, "z_min": lo[2], "on_bed": abs(lo[2]) <= BED_TOL, "fits_build_volume": None}
    d.update(found)
    if d["open_edges"] is not None:
        d["watertight"] = d["open_edges"] == 0 and d["triangles"] > 0
        d["manifold"] = d["watertight"] and d["nonmanifold_edges"] == 0
    if build_volume is not None:                     # 놓인 자세 그대로. 돌려서 들어가는지는 안 본다
        d["fits_build_volume"] = all(s <= b + 1e-6 for s, b in zip(size, build_volume))

    count, unit = (d["solids"], "솔리드") if kind == "shape" else (d["bodies"], "덩어리")
    warn = []
    if d["brep_valid"] is False:
        warn.append("B-rep 이 유효하지 않다 (is_valid False)")
    if count == 0:
        warn.append(f"{unit}가 없다 — 면이나 스케치만 있는 형상")
    elif expect_solids is not None and count is not None and count != expect_solids:
        warn.append(f"{unit}가 {count} 개다 (기대 {expect_solids})")
    elif expect_solids is None and count is not None and count > 1:
        warn.append(f"{unit}가 {count} 개다 — 의도한 것이면 expect_solids={count} 로 알려 준다")
    if d["watertight"] is False:
        warn.append(f"메시가 닫혀 있지 않다 (열린 모서리 {d['open_edges']} 개)")
    elif d["manifold"] is False:
        warn.append(f"메시에 셋 이상의 면이 만나는 모서리가 {d['nonmanifold_edges']} 개 있다")
    if d["fits_build_volume"] is False:
        warn.append("출력 가능 크기를 넘는다: " + " x ".join(f"{s:.1f}" for s in size))
    d["warnings"] = warn
    return d


def audit_shape(shape, *, build_volume=None, expect_solids: int | None = None) -> dict:
    """출력 전 점검. 문제는 warnings 에 문장으로 모인다.

    expect_solids 를 안 주면 1 개를 기대한다. build_volume 은 (x, y, z) mm.
    메시 점검은 면이 MAX_FACES 를 넘으면 건너뛰고 mesh_check 에 이유를 남긴다.
    오버행과 벽 두께는 보지 않는다.
    """
    s = _as_shape(shape)
    parts = _parts(s)
    bounds = _bounds(s)
    found = {"brep_valid": bool(s.is_valid), "solids": len(s.solids())}
    faces = len(s.faces())
    if faces > MAX_FACES:
        found["mesh_check"] = f"skipped (faces {faces:,} > {MAX_FACES:,})"
    else:
        try:
            found.update(_shape_mesh_stats(parts, math.dist(*bounds)))
        except OverflowError as e:
            found["mesh_check"] = f"skipped ({e})"
        except Exception as e:
            found["mesh_check"] = f"failed ({type(e).__name__}: {e})"
    return _audit_result("shape", bounds, build_volume, expect_solids, **found)


def audit_file(path, *, build_volume=None, expect_solids: int | None = None) -> dict:
    """STEP 또는 STL 파일을 점검한다. STL 은 솔리드 대신 떨어진 덩어리 수를 센다."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext in (".step", ".stp"):
        from build123d import import_step

        return audit_shape(import_step(str(path)), build_volume=build_volume, expect_solids=expect_solids)
    if ext != ".stl":
        raise ValueError(f"STEP 이나 STL 만 볼 수 있다: {path.name}")
    import trimesh

    mesh = trimesh.load(str(path), force="mesh", process=False)
    if path.stat().st_size > MAX_STL_BYTES:
        found = {"mesh_check": f"skipped (file > {MAX_STL_BYTES // 1_000_000} MB)"}
    else:
        found = _mesh_stats(mesh.vertices, mesh.faces, (1e-6, 1e-5, 1e-4))
    return _audit_result("mesh", ([float(v) for v in mesh.bounds[0]], [float(v) for v in mesh.bounds[1]]),
                         build_volume, expect_solids, **found)


def format_audit(d: dict) -> str:
    """점검 결과 한 줄 (warnings 는 따로 출력한다)."""
    def yes(value, good, bad):
        return "?" if value is None else good if value else bad

    items = []
    if d["type"] == "shape":
        items += [yes(d["brep_valid"], "valid", "INVALID"), f"solids {d['solids']}"]
    if d["mesh_check"] == "ok":
        items += [yes(d["watertight"], "watertight", "NOT WATERTIGHT"), f"bodies {d['bodies']}"]
        if d["voids"]:
            items.append(f"sealed voids {d['voids']}")
    else:
        items.append(f"mesh check {d['mesh_check']}")
    items.append("on bed (z=0)" if d["on_bed"] else f"z min {d['z_min']:.2f}")
    if d["fits_build_volume"] is not None:
        items.append(yes(d["fits_build_volume"], "fits build volume", "TOO BIG"))
    return ("OK" if not d["warnings"] else "CHECK") + ": " + ", ".join(items)


# ---------------------------------------------------------------- acceptance criteria

def _matches(actual, target, tol: float) -> bool:
    if isinstance(target, (list, tuple)):
        return (isinstance(actual, (list, tuple)) and len(actual) == len(target)
                and all(_matches(a, t, tol) for a, t in zip(actual, target)))
    if target is None or isinstance(target, (bool, str)) or isinstance(actual, bool):
        return actual == target
    try:
        return abs(float(actual) - float(target)) <= tol + 1e-9
    except (TypeError, ValueError):
        return False


def _show(value) -> str:
    if isinstance(value, (list, tuple)):
        return "(" + ", ".join(_show(v) for v in value) + ")"
    return f"{value:.4g}" if isinstance(value, float) and abs(value) < 1 else (
        f"{value:.3f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value))


class Checks:
    """README 의 acceptance criteria 를 모아 끝에 PASS/FAIL 로 출력한다.

        c = Checks()
        c.expect("외경", bb.size.X, 30, tol=0.1)
        c.report()                      # raise_on_fail=True 면 실패 시 AssertionError
    """

    def __init__(self):
        self.results: list[tuple[bool, str]] = []

    def expect(self, label: str, actual, target, tol: float = 0.01) -> bool:
        """|actual - target| <= tol. 문자열·bool·None 은 같은지, 리스트는 원소마다 본다."""
        ok = _matches(actual, target, tol)
        exact = target is None or isinstance(target, (bool, str))
        want = _show(target) + ("" if exact else f" ± {tol:g}")
        self.results.append((ok, f"{'PASS' if ok else 'FAIL'}  {label}: {_show(actual)} (기준 {want})"))
        return ok

    @property
    def ok(self) -> bool:
        return all(ok for ok, _ in self.results)

    def report(self, raise_on_fail: bool = False) -> bool:
        print("[checks]")
        for _, line in self.results:
            print(f"  {line}")
        failed = [line for ok, line in self.results if not ok]
        print(f"  {len(self.results) - len(failed)}/{len(self.results)} passed"
              + (f", {len(failed)} FAILED" if failed else ""))
        if failed and raise_on_fail:
            raise AssertionError("acceptance criteria 실패:\n" + "\n".join(failed))
        return not failed


def expect(label: str, actual, target, tol: float = 0.01) -> bool:
    """하나만 볼 때. 바로 한 줄 출력하고 결과를 돌려준다. 여러 개면 Checks 를 쓴다."""
    c = Checks()
    ok = c.expect(label, actual, target, tol)
    print(c.results[0][1])
    return ok
