"""check.py 자가 점검 — 답을 손으로 계산할 수 있는 형상으로 확인한다.

    uv run python -m models._lib.selftest [--png 폴더]

하나라도 틀리면 종료 코드 1. build123d 를 올린 뒤 regress 와 함께 돌린다.
--png 를 주면 단면 렌더를 그 폴더에 남긴다 (안 주면 임시 폴더에 만들고 버린다).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import math
import sys
import tempfile
from pathlib import Path

from build123d import Box, BuildPart, Compound, Cylinder, Face, Mode, Pos, Rot, Sphere, export_step, export_stl

from models._lib import iter as iter_mod
from models._lib.check import (
    Checks, audit_file, audit_shape, clearance, expect, interference, render_section, section,
)


def hollow_box():
    """40³ 상자 속에 30³ 빈 방 (밀폐)."""
    with BuildPart() as p:
        Box(40, 40, 40)
        Box(30, 30, 30, mode=Mode.SUBTRACT)
    return p.part


def two_parts(c: Checks):
    a = Box(10, 10, 10)
    r = clearance(a, Pos(10.2, 0, 0) * Box(10, 10, 10))
    c.expect("0.2 떨어진 상자: 상태", r["status"], "apart")
    c.expect("0.2 떨어진 상자: 거리", r["distance"], 0.2, 1e-6)
    c.expect("0.2 떨어진 상자: 가까운 점 x", [r["point_a"][0], r["point_b"][0]], [5, 5.2], 1e-6)

    r = clearance(a, Pos(10, 0, 0) * Box(10, 10, 10))
    c.expect("맞닿은 상자", [r["status"], r["distance"], r["overlap_volume"]], ["touching", 0, 0], 1e-9)

    other = Pos(8, 1, 0) * Box(10, 10, 10)           # 2 x 9 x 10 겹침
    r = interference(a, other)
    c.expect("겹친 상자: 부피", r["volume"], 180, 1e-6)
    c.expect("겹친 상자: 겹친 자리", r["bbox_min"] + r["bbox_max"], [3, -4, -5, 5, 5, 5], 1e-5)
    c.expect("겹친 상자: 상태", clearance(a, other)["status"], "interpenetrating")
    c.expect("안 겹친 상자", [interference(a, Pos(30, 0, 0) * a)[k] for k in ("volume", "bbox_min", "error")],
             [0, None, None])

    r = clearance(a, Box(2, 2, 2))
    c.expect("속에 파묻힌 상자", [r["status"], r["overlap_volume"]], ["interpenetrating", 8], 1e-6)
    r = clearance(hollow_box(), Box(20, 20, 20))
    c.expect("빈 방 속의 상자 (안 닿음)", [r["status"], r["distance"]], ["apart", 5], 1e-6)

    with BuildPart() as hole:
        Box(20, 20, 10)
        Cylinder(4.15, 10, mode=Mode.SUBTRACT)
    r = clearance(hole.part, Cylinder(4, 10))
    c.expect("Ø8 핀 / Ø8.3 구멍", [r["status"], r["distance"]], ["apart", 0.15], 1e-6)
    r = clearance([a, Pos(50, 0, 0) * a], Pos(61, 0, 0) * a)
    c.expect("여러 솔리드 중 가장 가까운 것", r["distance"], 1, 1e-6)
    c.expect("솔리드가 아니면 error", interference(a, Face.make_rect(5, 5))["error"] is None, False)
    c.expect("빈 형상이면 error", interference(a, None)["error"] is None, False)


def sections(c: Checks, png_dir: Path):
    c.expect("원기둥 단면 = πr²", section(Cylinder(5, 20), "Z", 3)["area"], math.pi * 25, 1e-4)
    c.expect("원기둥 세로 단면", section(Cylinder(5, 20), "X", 0)["area"], 200, 1e-4)
    box = hollow_box()
    r = section(box, "X", 0)
    c.expect("속 빈 상자 단면 = 바깥 - 안", r["area"], 40 * 40 - 30 * 30, 1e-4)
    c.expect("속 빈 상자 단면 크기", r["bbox_size"], [0, 40, 40], 1e-4)
    c.expect("벽 속 단면", section(box, "Z", 18)["area"], 1600, 1e-4)
    c.expect("빗나간 평면", [section(box, "Z", 99)[k] for k in ("area", "bbox_min")], [0, None])
    c.expect("면과 겹친 평면 표시", [section(box, "Z", 15)["on_face"], r["on_face"]], [True, False])
    nested = box + Sphere(8)                         # 빈 방 속의 구: 고리 + 섬
    c.expect("빈 방 속 섬까지 더한 단면", section(nested, "Y", 0)["area"], 700 + math.pi * 64, 1e-3)

    import numpy as np
    from PIL import Image

    # 자른 면은 색이 있고, 빈 방의 안쪽은 회색이어야 한다
    for axis in "XYZ":
        png = render_section(nested, axis, 0, png_dir / f"selftest_{axis}0.png")
        img = np.asarray(Image.open(png).convert("RGB")).astype(int)
        h, w = img.shape[:2]
        colored = img.max(axis=2) - img.min(axis=2) > 60
        rows, cols = np.where(colored)
        side = cols.max() - cols.min()               # 40 mm 에 해당하는 픽셀
        room = colored[h // 2, w // 2 + int(side * 11.5 / 40)]
        wall = colored[h // 2, w // 2 + int(side * 17.5 / 40)]
        c.expect(f"단면 그림 {axis}: 벽 / 빈 방 / 구", [bool(wall), bool(room), bool(colored[h // 2, w // 2])],
                 [True, False, True])


def audits(c: Checks, tmp: Path):
    good = Pos(0, 0, 5) * Box(10, 10, 10)
    d = audit_shape(good, build_volume=(256, 256, 256))
    c.expect("멀쩡한 상자", [d[k] for k in ("brep_valid", "solids", "watertight", "manifold", "bodies", "on_bed",
                                       "fits_build_volume")], [True, 1, True, True, 1, True, True])
    c.expect("멀쩡한 상자: 경고 수", len(d["warnings"]), 0)
    d = audit_shape(Box(300, 10, 10), build_volume=(256, 256, 256))
    c.expect("너무 크고 떠 있음", [d["fits_build_volume"], d["on_bed"], len(d["warnings"])], [False, False, 1])
    d = audit_shape(hollow_box())
    c.expect("밀폐된 빈 방: 덩어리 / 빈 속", [d["watertight"], d["bodies"], d["voids"]], [True, 1, 1])
    curved = Rot(20, 30, 40) * (Cylinder(10, 30) - Cylinder(6, 30) + Pos(12, 0, 0) * Sphere(6))
    c.expect("기울어진 곡면", audit_shape(curved)["manifold"], True)

    two = Compound([good, Pos(20, 0, 0) * good])
    d = audit_shape(two)
    c.expect("두 덩어리", [d["solids"], d["bodies"], len(d["warnings"])], [2, 2, 1])
    c.expect("두 덩어리, 의도한 것", len(audit_shape(two, expect_solids=2)["warnings"]), 0)
    c.expect("면만 있는 형상: 경고", bool(audit_shape(Face.make_rect(5, 5))["warnings"]), True)

    import trimesh

    export_step(two, str(tmp / "two.step"))
    export_stl(two, str(tmp / "two.stl"))
    c.expect("STEP 파일", [audit_file(tmp / "two.step")[k] for k in ("solids", "watertight")], [2, True])
    c.expect("STL 파일", [audit_file(tmp / "two.stl")[k] for k in ("bodies", "watertight")], [2, True])
    box = trimesh.creation.box((10, 10, 10))
    trimesh.Trimesh(box.vertices, box.faces[:-1]).export(tmp / "open.stl")
    d = audit_file(tmp / "open.stl")
    c.expect("삼각형 하나 뺀 STL", [d["watertight"], d["open_edges"], len(d["warnings"])], [False, 3, 1])

    # 점검이 원본에 테셀레이션을 남기면 뒤따르는 STL 이 달라진다
    fresh, used = Cylinder(10, 30), Cylinder(10, 30)
    audit_shape(used), render_section(used, "X", 0, tmp / "x.png"), section(used, "X", 0)
    for name, part in (("fresh", fresh), ("used", used)):
        export_stl(part, str(tmp / f"{name}.stl"), tolerance=0.5, angular_tolerance=0.8)
    c.expect("점검이 원본을 바꾸지 않음", (tmp / "used.stl").stat().st_size, (tmp / "fresh.stl").stat().st_size, 0)


def expects(c: Checks):
    inner = Checks()
    with contextlib.redirect_stdout(io.StringIO()) as out:
        got = [inner.expect("경계", 30.1, 30, 0.1), inner.expect("벗어남", 30.11, 30, 0.1),
               inner.expect("못 잰 값", None, 30), expect("하나만", 8, 8)]
        report = inner.report()
        try:
            inner.report(raise_on_fail=True)
            raised = False
        except AssertionError:
            raised = True
    c.expect("expect 판정", got, [True, False, False, True])
    c.expect("report 결과 / 예외", [report, raised], [False, True])
    c.expect("report 요약 줄", "1/3 passed, 2 FAILED" in out.getvalue(), True)


def finalize(c: Checks, tmp: Path):
    import json

    project = tmp / "proj"
    project.mkdir()
    with contextlib.redirect_stdout(io.StringIO()) as out:
        n = iter_mod.finalize_iteration(Compound([hollow_box(), Pos(60, 0, 0) * Box(5, 5, 5)]),
                                        project_dir=project, sections=[("X", 0), ("Z", 2.5), ("Z", 999)])
    files = {p.name for p in (project / "intermediate").iterdir()}
    data = json.loads((project / "intermediate" / "iter_001.json").read_text(encoding="utf-8"))
    c.expect("finalize: 단면 그림", {"iter_001_sec_X0.png", "iter_001_sec_Z2.5.png"} <= files, True)
    c.expect("finalize: 기본 그림 그대로", {f"iter_001_{v}.png" for v in ("iso", "front", "top", "side")} <= files, True)
    c.expect("finalize: JSON", [n, data["solids"], data["audit"]["solids"], data["audit"]["watertight"]],
             [1, 2, 2, True])
    c.expect("finalize: 경고 출력, 빗나간 단면은 막지 않음",
             ["WARNING" in out.getvalue(), "section Z=999: failed" in out.getvalue()], [True, True])


def main() -> int:
    ap = argparse.ArgumentParser(prog="models._lib.selftest", description="check.py 자가 점검")
    ap.add_argument("--png", help="단면 렌더를 남길 폴더")
    args = ap.parse_args()
    c = Checks()
    with tempfile.TemporaryDirectory(prefix="selftest_") as tmp:
        tmp = Path(tmp)
        png_dir = Path(args.png) if args.png else tmp
        png_dir.mkdir(parents=True, exist_ok=True)
        for name, run in (("두 파트", lambda: two_parts(c)), ("단면", lambda: sections(c, png_dir)),
                          ("점검", lambda: audits(c, tmp)), ("expect", lambda: expects(c)),
                          ("finalize_iteration", lambda: finalize(c, tmp))):
            try:
                run()
            except Exception as e:
                c.expect(f"{name}: 예외 없이 끝남", f"{type(e).__name__}: {e}", "ok")
    return 0 if c.report() else 1


if __name__ == "__main__":
    sys.exit(main())
