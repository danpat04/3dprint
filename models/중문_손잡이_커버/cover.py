"""중문 손잡이 아래쪽 안전 커버 — 좌우 2피스, M3 나사 체결. 단순히 감싸는 둥근 상자 형태.

좌표계는 handle.py 와 같다 (문 표면 y=0, 손잡이 +y 돌출, z 위, 분할면 x=0).

몸체 = 측면(YZ) 윤곽을 x 로 압출한 것 ∩ 정면(XZ) 윤곽을 y 로 압출한 것, 교차선은 R_BLEND 로 블렌딩.
  - YZ 윤곽: 문 쪽 수직 / 선반 / ㄷ자 안쪽 R_COVE 코브 / 세로 바 안쪽 벽 / 상단 /
             뒷면 수직 / 뒤쪽 아래 모서리 R_CORNER / 바닥 (출력 시 모두 수직 벽이라 라운드가 자유롭다)
  - XZ 윤곽: 폭 2·HALF_X 수직 옆면 + 같은 반지름의 반원 바닥 (캡슐)
    (옆면은 출력 시 평평한 윗면이 되어 다리미질 가능. 완만한 기울기나 솟은 능선은 계단이 생겨 피한다)
공동이 L자라 손잡이에 형상 잠김되고 좌우 두 조각은 x 방향 M3 나사 + 오른쪽 분할면 히트셋 인서트로 조인다.
"""
import math

from build123d import (Box, Cone, Cylinder, Face, Line, Location, Solid, ThreePointArc, Vector,
                       Vertex, Wire, extrude)

from models.중문_손잡이_커버.handle import TUBE, DEPTH

# --- 설계 파라미터 ---------------------------------------------------------
TAPE_T = 0.5           # 손잡이에 띠로 감는 자기융착 실리콘 테이프 두께 (당겨 감으면 ≈0.4)
CLEAR_X = 0.4          # 좌우 면 여유: 당겨 감은 한 겹이 살짝 눌리며 잡도록
CLEAR = 1.0            # 위아래·앞뒤 면 여유: 한 겹 위로 0.5~0.6 뜸. 이음매(두 겹 ≈0.9)는 이 면에 둔다
WALL = 7.0             # 좌우 벽 두께
WALL_BACK = 11.0       # 뒷벽 두께 (공동 뒤를 지나는 4번 나사 우물 자리: 11 + R_BLEND 8 에서 우물 둘레 살 ≥ 1 mm)
WALL_BOT = 10.0        # 바닥 벽 두께 (공동 바닥 모서리에서 ≈5 mm 남음)
SHELF = 12.0           # 아래 다리 윗면 위 선반 두께 (나사가 지나감)
WALL_IN = 12.0         # 세로 바 안쪽(문 쪽) 벽 두께 (3번 나사 우물이 지나감)
BAR_COVER = 50.0       # 아래 다리 윗면에서 세로 바를 더 덮는 높이
DOOR_GAP = 0.8         # 문과 커버 사이 틈
R_COVE = 25.0          # ㄷ자 안쪽 모서리 코브 반지름 (비우는 곡선)
# 정면 바닥 반원 반지름 R_DROP 은 옆면 반폭(HALF_X)과 같다 (캡슐). 출력(분할면 아래) 시 옆면이
# 평면 한 장이 되고 가장자리만 말려 계단 링이 거의 없다 (아래 HALF_X 뒤에서 정의)
R_CORNER = 15.0        # 측면: 뒤쪽 아래 모서리 라운드 (일정 곡률)
R_BLEND = 8.0          # YZ·XZ 두 압출의 교차선 블렌딩 (뒷면 수직 모서리 포함). 4번 나사 우물 자리 때문에 R8
R_TOP = 5.0            # 상단 테두리 라운드
R_INNER = 4.0          # 코브·선반·안쪽 벽의 측면 모서리 라운드 (나사 머리 자리와 간섭 제한)
R_DOOR = 2.0           # 문 쪽 테두리 라운드

# 나사 M3 × 25 버튼헤드 육각(ISO 7380) + M3 평와셔(OD 7): 왼쪽 바깥면의 우물 바닥(머리 자리) → 분할면 통과 → 오른쪽 분할면 히트셋 인서트
SCREW_D = 3.4
SCREW_LEN = 25.0       # 머리 제외 길이
HEAD_D = 7.4           # 우물 지름 (M3 평와셔 OD 7 + 여유; 십자 드라이버 축도 통과)
INSERT_D = 3.9         # 인서트 구멍 지름. 실측: 매끈한 몸통 최소 외경 3.6, 길이 5 (널링 ≈4.0) → 널링보다 조금 작게
INSERT_L = 5.0         # 인서트 길이
INSERT_DEPTH = INSERT_L + 1.5      # 구멍 깊이: 밀려난 플라스틱 여유
TIP_DEPTH = 12.0       # 분할면부터 나사 끝 여유 구멍 깊이 (나사가 분할면 너머 8.5 mm 들어감)
ENGAGE = 8.5           # 나사가 분할면 너머 들어가는 길이 (인서트 5 를 지나 여유 구멍까지)
SEAT_X = -(SCREW_LEN - ENGAGE)   # 머리 자리(우물 바닥) x = -16.5
MELT_D, MELT_DEPTH = 5.0, 0.6      # 입구 녹은 살 받는 얕은 자리
SCREW_POS = [(20.0, 34.0), (33.75, 64.5), (70.9, 15.0), (70.9, 65.0)]   # (y, z) — 앞아래(선반) · 앞위(안쪽 벽) · 뒤아래 · 뒤위(뒷벽): 분할면 네 귀퉁이

# --- 유도 치수 -------------------------------------------------------------
HALF_X = TUBE / 2 + CLEAR + WALL           # 세로 바 커버 반폭 (x)
R_DROP = HALF_X                            # 정면 바닥 반원 반지름 = 옆면 반폭 (캡슐)
Y0, Y1 = DOOR_GAP, DEPTH + CLEAR + WALL_BACK   # 문 틈 / 뒷면 수직면
Z0, Z1 = -(CLEAR + WALL_BOT), TUBE + BAR_COVER  # 바닥 최저 / 상단
Z_DROP = Z0 + R_DROP                       # 정면 원호 중심 (z)
Y_IN = DEPTH - TUBE - CLEAR - WALL_IN      # 세로 바 커버 안쪽 벽 면 (y)
Z_SHELF = TUBE + CLEAR + SHELF             # 선반 윗면 (z)
CAV_HX = TUBE / 2 + CLEAR_X                # 공동 반폭 (좌우)
X_EXT = R_DROP + 5                         # YZ 압출 반폭 (XZ 윤곽보다 넓게)
EPS = 1e-3

# 측면 윤곽의 바닥은 정면 반원 최저점보다 조금 낮게 두어 접선 겹침을 피한다 (실제 바닥은 정면 반원이 정한다)
ZB = Z0 - 2.0
C_CORNER = (Y1 - R_CORNER, ZB + R_CORNER)                       # 뒤쪽 아래 모서리 호 중심 (y, z)


def _box(x0, x1, y0, y1, z0, z1):
    return Solid(Box(x1 - x0, y1 - y0, z1 - z0, align=None).moved(Location((x0, y0, z0))).wrapped)


def _arc_mid(center, r, a0, a1):
    """a0 → a1 로 짧은 쪽으로 도는 호의 중간점."""
    da = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
    a = a0 + da / 2
    return (center[0] + r * math.cos(a), center[1] + r * math.sin(a))


def make_yz_body():
    """측면 윤곽을 x 로 압출한 솔리드."""
    x = -X_EXT
    P = lambda yz: (x, yz[0], yz[1])
    m_corner = _arc_mid(C_CORNER, R_CORNER, -math.pi / 2, 0.0)          # 바닥 → 뒷면 (볼록)
    c_cove = (Y_IN - R_COVE, Z_SHELF + R_COVE)
    m_cove = _arc_mid(c_cove, R_COVE, 0.0, -math.pi / 2)                  # 코브 (오목)
    pts = {
        "door_bot": (Y0, ZB), "corner0": (C_CORNER[0], ZB), "corner1": (Y1, C_CORNER[1]),
        "top_back": (Y1, Z1), "top_in": (Y_IN, Z1), "cove_top": (Y_IN, Z_SHELF + R_COVE),
        "cove_end": (Y_IN - R_COVE, Z_SHELF), "shelf_door": (Y0, Z_SHELF),
    }
    edges = [
        Line(P(pts["door_bot"]), P(pts["corner0"])),
        ThreePointArc(P(pts["corner0"]), P(m_corner), P(pts["corner1"])),
        Line(P(pts["corner1"]), P(pts["top_back"])),
        Line(P(pts["top_back"]), P(pts["top_in"])),
        Line(P(pts["top_in"]), P(pts["cove_top"])),
        ThreePointArc(P(pts["cove_top"]), P(m_cove), P(pts["cove_end"])),
        Line(P(pts["cove_end"]), P(pts["shelf_door"])),
        Line(P(pts["shelf_door"]), P(pts["door_bot"])),
    ]
    return Solid(extrude(Face(Wire(edges)), amount=2 * X_EXT, dir=Vector(1, 0, 0)).wrapped)


def make_xz_body():
    """정면 캡슐 윤곽(수직 옆면 + 반원 바닥)을 y 로 압출한 솔리드."""
    y0, y1 = Y0 - 1, Y1 + 2
    P = lambda xz: (xz[0], y0, xz[1])
    top = Z1 + 1
    edges = [
        Line(P((-HALF_X, top)), P((-HALF_X, Z_DROP))),
        ThreePointArc(P((-HALF_X, Z_DROP)), P((0, Z0)), P((HALF_X, Z_DROP))),
        Line(P((HALF_X, Z_DROP)), P((HALF_X, top))),
        Line(P((HALF_X, top)), P((-HALF_X, top))),
    ]
    return Solid(extrude(Face(Wire(edges)), amount=y1 - y0, dir=Vector(0, 1, 0)).wrapped)


def _on(shape, pt):
    return min(f.distance_to(Vertex(*pt)) for f in shape.faces()) < 1e-3


def make_block():
    yz, xz = make_yz_body(), make_xz_body()
    blk = yz & xz

    def edges_where(pred):
        return [e for e in blk.edges() if pred(e.center(), e)]

    # 1) 두 압출의 교차선(뒷면 수직 모서리·뒤아래 코너) 블렌딩
    blend = [e for e in blk.edges()
             if _on(yz, e.position_at(0.5)) and _on(xz, e.position_at(0.5))
             and e.center().Y > Y_IN + 1 and e.center().Z < Z1 - EPS]
    blk = blk.fillet(R_BLEND, blend)
    # 2) 안쪽 윤곽(선반·코브·안쪽 벽)의 좌우 측면 모서리 — 작게
    inner = edges_where(lambda c, e: abs(c.X) > HALF_X - EPS
                        and c.Y > Y0 + EPS and c.Y < Y_IN + 0.5
                        and c.Z > Z0 + EPS and c.Z < Z1 - EPS and e.length < 60)
    blk = blk.fillet(R_INNER, inner)
    # 3) 상단 테두리
    top = edges_where(lambda c, e: abs(c.Z - Z1) < EPS and abs(c.Y - Y0) > EPS)
    blk = blk.fillet(R_TOP, top)
    # 4) 문 쪽 테두리
    door = edges_where(lambda c, e: abs(c.Y - Y0) < EPS)
    blk = blk.fillet(R_DOOR, door)

    # L자 공동: 아래 다리 + 세로 바
    leg = _box(-CAV_HX, CAV_HX, -5, DEPTH + CLEAR, -CLEAR, TUBE + CLEAR)
    bar = _box(-CAV_HX, CAV_HX, DEPTH - TUBE - CLEAR, DEPTH + CLEAR, -CLEAR, Z1 + 10)
    return blk - leg - bar


def make_halves():
    blk = make_block()
    big = 500.0
    left = blk - _box(0, big, -big / 2, big / 2, -big / 2, big / 2)
    right = blk - _box(-big, 0, -big / 2, big / 2, -big / 2, big / 2)

    for y, z in SCREW_POS:
        def xcyl(d, x_from, x_to):   # x 축 방향 원통
            return (Cylinder(d / 2, x_to - x_from, align=None)
                    .moved(Location((0, 0, 0), (0, 90, 0)))
                    .moved(Location((x_from, y, z))))
        # 왼쪽: 바깥면에서 머리 자리(SEAT_X)까지 Ø HEAD_D 우물 + 분할면까지 관통 구멍
        left -= xcyl(SCREW_D, -X_EXT, 1)
        left -= xcyl(HEAD_D, -X_EXT, SEAT_X)
        # 오른쪽: 분할면에서 들어가는 히트셋 인서트 구멍 + 나사 끝 여유 구멍 + 입구 녹은 살 자리
        right -= xcyl(SCREW_D, -1, TIP_DEPTH)
        # 구멍 끝은 45° 원뿔(드릴 끝) — 브리징 없이 자기 지지되는 천장
        right -= (Cone(SCREW_D / 2, 0, SCREW_D / 2, align=None)
                  .moved(Location((0, 0, 0), (0, 90, 0))).moved(Location((TIP_DEPTH, y, z))))
        right -= xcyl(INSERT_D, -1, INSERT_DEPTH)
        right -= xcyl(MELT_D, -1, MELT_DEPTH)
    return left, right
