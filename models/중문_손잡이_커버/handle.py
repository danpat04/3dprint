"""중문 손잡이 참조 모델 (커버가 끼워질 대상).

좌표계: 문 표면 = XZ 평면 (y=0), 손잡이는 +y 로 돌출. z 는 위.
ㄷ 자는 문 쪽이 열린 방향 — 위·아래 다리가 문에 붙고, 세로 바가 둘을 잇는다.
"""
from build123d import Box, Location
from models._lib.iter import finalize_iteration

TUBE = 25.65        # 사각 파이프 단면 한 변
DEPTH = 66.4        # 문 표면 ~ 손잡이 가장 바깥 면
HEIGHT = 360.0      # 전체 높이 (대략)
DOOR_T = 12.0       # 문 조각 (맥락 표시용)
DOOR_PAD = 40.0     # 문 조각 여유


def make_handle():
    # 세로 바: 바깥면이 y=DEPTH, x 는 중심 0
    bar = Box(TUBE, TUBE, HEIGHT, align=None).moved(Location((-TUBE / 2, DEPTH - TUBE, 0)))
    legs = [
        Box(TUBE, DEPTH, TUBE, align=None).moved(Location((-TUBE / 2, 0, z0)))
        for z0 in (0.0, HEIGHT - TUBE)
    ]
    return bar + legs[0] + legs[1]


def make_door():
    return Box(TUBE + 2 * DOOR_PAD, DOOR_T, HEIGHT + 2 * DOOR_PAD, align=None).moved(
        Location((-(TUBE / 2 + DOOR_PAD), -DOOR_T, -DOOR_PAD))
    )


handle_part = make_handle()
door_part = make_door()

if __name__ == "__main__":
    finalize_iteration(handle_part + door_part, suffix="_handle")
