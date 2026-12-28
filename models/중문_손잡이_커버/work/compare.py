"""비교용: 1안(정면 캡슐 — 바닥 반원 반지름 = 옆면 반폭) vs 3안(iter 020, cover.py 그대로).
본 모델은 건드리지 않고 cover.py 소스를 패치해 임시 모듈로 1안을 만든다.
출력 방향(분할면 아래) 렌더와 정면(문 앞) 렌더를 같은 카메라로 저장한다."""
import math, re, types
from pathlib import Path

import f3d
from build123d import Compound, Location, export_step

from models.중문_손잡이_커버 import cover as opt3
from models.중문_손잡이_커버.handle import handle_part, door_part

HERE = Path(__file__).resolve().parent.parent
OUT = HERE / "intermediate"

# --- 1안 모듈: R_DROP 을 옆면 반폭과 같게, 정면 윤곽을 '직선 + 반원' 한 장으로 -------------
src = (HERE / "cover.py").read_text()
src = src.replace("R_DROP = 27.0", f"R_DROP = {opt3.HALF_X:.3f}")
new_xz = '''def make_xz_body():
    y0, y1 = Y0 - 1, Y1 + BULGE + 2
    P = lambda xz: (xz[0], y0, xz[1])
    top = Z1 + 1
    edges = [
        Line(P((-HALF_X, top)), P((-HALF_X, Z_DROP))),
        ThreePointArc(P((-HALF_X, Z_DROP)), P((0, Z0)), P((HALF_X, Z_DROP))),
        Line(P((HALF_X, Z_DROP)), P((HALF_X, top))),
        Line(P((HALF_X, top)), P((-HALF_X, top))),
    ]
    return Solid(extrude(Face(Wire(edges)), amount=y1 - y0, dir=Vector(0, 1, 0)).wrapped)


'''
src = src[:src.index("def make_xz_body():")] + new_xz + src[src.index("def _on("):]
opt1 = types.ModuleType("cover_opt1"); opt1.__file__ = str(HERE / "cover_opt1.py")
exec(compile(src, "cover_opt1", "exec"), opt1.__dict__)

def print_orient(left):
    p = left.moved(Location((0, 0, 0), (0, 90, 0)))
    bb = p.bounding_box()
    return p.moved(Location((-bb.min.X, -bb.min.Y, -bb.min.Z)))

def render(path, out, view):
    f3d.Engine.autoload_plugins()
    eng = f3d.Engine.create(offscreen=True); eng.window.size = (1024, 768)
    eng.options["scene.up_direction"] = "+Z"; eng.options["render.effect.ambient_occlusion"] = True
    eng.scene.add(str(path))
    cam = eng.window.camera; cam.reset_to_bounds(); st = cam.state
    f = tuple(st.focal_point); d = math.dist(st.position, f)
    if view == "print":      # 출력 방향: 위에서 비스듬히
        cam.position = (f[0] - d*0.6, f[1] - d*0.7, f[2] + d*0.9)
    elif view == "printlow":  # 낮은 각도 — 윗면 경사가 잘 보이게
        cam.position = (f[0] - d*0.3, f[1] - d*1.1, f[2] + d*0.35)
    else:                     # 문 앞에서 정면
        cam.position = (f[0], f[1] + d*1.1, f[2])
    cam.focal_point = f; cam.view_up = (0, 0, 1)
    eng.window.render_to_image().save(str(out))

for tag, mod in (("opt1", opt1), ("opt3", opt3)):
    left, right = mod.make_halves()
    lp = print_orient(left)
    pstep = OUT / f"compare_{tag}_print.step"; export_step(lp, str(pstep))
    astep = OUT / f"compare_{tag}_assembly.step"
    export_step(Compound([handle_part, door_part, left, right]), str(astep))
    render(pstep, OUT / f"compare_{tag}_print.png", "print")
    render(pstep, OUT / f"compare_{tag}_printlow.png", "printlow")
    render(astep, OUT / f"compare_{tag}_front.png", "front")
    bb = left.bounding_box()
    print(tag, "left valid", left.is_valid, "x", round(bb.min.X,1), "y", round(bb.max.Y,1), "z", round(bb.min.Z,1), round(bb.max.Z,1))

# 패널 확인용 1안 조립
export_step(Compound([handle_part, door_part, *opt1.make_halves()]), str(HERE / "exports" / "중문_손잡이_커버_opt1.step"))
print("done")
