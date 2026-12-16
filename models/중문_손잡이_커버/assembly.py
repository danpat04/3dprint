"""손잡이 + 커버 좌우 조각 조립 렌더 및 각 조각 export."""
from build123d import Compound
from models._lib.iter import finalize_iteration, next_iter_number
from models.중문_손잡이_커버.handle import handle_part, door_part
from models.중문_손잡이_커버.cover import make_halves

left, right = make_halves()

if __name__ == "__main__":
    n = next_iter_number()
    finalize_iteration(left, suffix="_left", iter_num=n, show_in_viewer=False)
    finalize_iteration(right, suffix="_right", iter_num=n, show_in_viewer=False)
    finalize_iteration(Compound([handle_part, door_part, left, right]), iter_num=n)
