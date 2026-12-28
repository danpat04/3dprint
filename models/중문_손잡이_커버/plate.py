"""출력용 배치: 좌우 반쪽을 분할면(x=0)이 베드(z=0)에 닿게 눕혀 나란히 놓는다.

exports/중문_손잡이_커버_print.step / .stl 을 만든다. 슬라이서에 그대로 올리면
서포트는 공동 천장에만("빌드 플레이트에서만") 필요하다.
"""
from pathlib import Path

from build123d import Compound, Location, export_stl
from models._lib.iter import finalize_iteration
from models.중문_손잡이_커버.cover import make_halves

GAP = 15.0   # 두 부품 사이 간격

left, right = make_halves()
# 왼쪽(x<0): y 축 +90° 회전 → z' = -x ≥ 0.  오른쪽(x>0): -90° → z' = x ≥ 0
left_p = left.moved(Location((0, 0, 0), (0, 90, 0)))
right_p = right.moved(Location((0, 0, 0), (0, -90, 0)))

# 베드 z=0 에 맞추고 x 방향으로 나란히
def ground(p):
    bb = p.bounding_box()
    return p.moved(Location((-bb.min.X, -bb.min.Y, -bb.min.Z)))

left_p = ground(left_p)
right_p = ground(right_p)
right_p = right_p.moved(Location((left_p.bounding_box().max.X + GAP, 0, 0)))

plate = Compound([left_p, right_p])

if __name__ == "__main__":
    bb = plate.bounding_box()
    print(f"배치 크기: {bb.max.X - bb.min.X:.1f} × {bb.max.Y - bb.min.Y:.1f} × 높이 {bb.max.Z - bb.min.Z:.1f} mm, 바닥 z={bb.min.Z:.2f}")
    finalize_iteration(plate, suffix="_print", show_in_viewer=False)
    stl = Path(__file__).resolve().parent / "exports" / "중문_손잡이_커버_print.stl"
    export_stl(plate, str(stl), tolerance=0.02, angular_tolerance=0.1)
    print("stl:", stl)
