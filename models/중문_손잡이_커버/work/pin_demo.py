"""설명용: 정렬 핀(필라멘트 토막) 개념 데모. 본 모델은 건드리지 않는다.
두 반쪽을 좌우로 벌려 놓고, 분할면의 Ø1.9 구멍과 거기 꽂히는 Ø1.75 × 10 필라멘트 토막을 보여준다."""
import math
from pathlib import Path

import f3d
from build123d import Compound, Cylinder, Location, export_step

from models.중문_손잡이_커버.cover import make_halves

HERE = Path(__file__).resolve().parent.parent
PIN_POS = [(60.0, -6.0), (70.9, 55.0)]   # (y, z): 다리 아래 바닥 벽 / 세로 바 커버 뒷벽 중간
PIN_HOLE_D, PIN_DEPTH = 1.9, 5.0           # 양쪽 각각 5 깊이 → 토막 길이 10
PIN_D, PIN_L = 1.75, 10.0
GAP = 12.0                                  # 데모용 벌림 (한쪽당)

def xcyl(d, x_from, x_to, y, z):
    return (Cylinder(d / 2, x_to - x_from, align=None)
            .moved(Location((0, 0, 0), (0, 90, 0))).moved(Location((x_from, y, z))))

left, right = make_halves()
for y, z in PIN_POS:
    left -= xcyl(PIN_HOLE_D, -PIN_DEPTH, 0.5, y, z)
    right -= xcyl(PIN_HOLE_D, -0.5, PIN_DEPTH, y, z)

left_d = left.moved(Location((-GAP, 0, 0)))
right_d = right.moved(Location((GAP, 0, 0)))
pins = [xcyl(PIN_D, GAP - PIN_DEPTH, GAP - PIN_DEPTH + PIN_L, y, z) for y, z in PIN_POS]   # 오른쪽 구멍에 반쯤 꽂힌 상태
demo = Compound([left_d, right_d, *pins])
out = HERE / "exports" / "중문_손잡이_커버_pin_demo.step"
export_step(demo, str(out))

f3d.Engine.autoload_plugins()
eng = f3d.Engine.create(offscreen=True); eng.window.size = (1024, 768)
eng.options["scene.up_direction"] = "+Z"; eng.options["render.effect.ambient_occlusion"] = True
eng.scene.add(str(out))
cam = eng.window.camera; cam.reset_to_bounds(); st = cam.state
f = tuple(st.focal_point); d = math.dist(st.position, f) * 0.9
cam.position = (f[0] + d*0.15, f[1] + d*0.9, f[2] + d*0.35); cam.focal_point = f; cam.view_up = (0, 0, 1)
eng.window.render_to_image().save(str(HERE / "intermediate" / "pin_demo.png"))
print("ok", out.name, "| left valid", left.is_valid, "right valid", right.is_valid)
