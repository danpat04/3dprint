"""models iteration helper.

`finalize_iteration(part)` 를 model.py 끝에서 호출하면:
  1. 호출 파일이 속한 디렉토리를 프로젝트 루트로 인식
  2. intermediate/ 의 기존 iter 번호를 스캔해 다음 번호 결정
  3. 해당 iter 의 STEP 파일과 4방향 PNG (iso/front/top/side) 저장
  4. exports/<프로젝트명>.step 을 최신 결과로 덮어쓰기
  5. 치수·부피·면 개수 등을 재고(measure.py) 출력 전 점검을 해서(check.py) 출력하고
     iter_NNN.json 으로 저장. 문제가 있으면 `!!! WARNING` 줄이 나온다
  6. sections= 를 주면 그 평면에서 자른 PNG 도 저장

확인은 modeler 패널에서 한다 (exports/ 를 읽는다). 구 ocp_vscode 뷰어로 밀어 넣던
show() 는 없앴다.
"""

from __future__ import annotations

import inspect
import json
import math
import re
from pathlib import Path

from build123d import export_step


_ITER_PAT = re.compile(r"iter_(\d{3})")
_RENDER_SIZE = (1024, 768)


def _caller_project_dir() -> Path:
    frame = inspect.stack()[2]
    return Path(frame.filename).resolve().parent


def _next_iter_number(intermediate_dir: Path) -> int:
    if not intermediate_dir.exists():
        return 1
    nums = [int(m.group(1)) for p in intermediate_dir.iterdir() if (m := _ITER_PAT.match(p.name))]
    return (max(nums) + 1) if nums else 1


def _render_four_views(model_path: Path, out_dir: Path, iter_num: int, suffix: str = "") -> list[Path]:
    import f3d

    f3d.Engine.autoload_plugins()
    engine = f3d.Engine.create(offscreen=True)
    engine.window.size = _RENDER_SIZE
    engine.options["scene.up_direction"] = "+Z"
    engine.options["render.effect.ambient_occlusion"] = True
    engine.options["render.effect.antialiasing.enable"] = True
    engine.scene.add(str(model_path))

    cam = engine.window.camera
    cam.reset_to_bounds()
    state = cam.state
    focal = tuple(state.focal_point)
    pos = tuple(state.position)
    # default fit distance는 default direction 기준이라, 다른 view 에서는 부족할 수 있음.
    # 어떤 view 에서도 fit 되도록 충분한 margin 적용.
    dist = math.sqrt(sum((p - f) ** 2 for p, f in zip(pos, focal))) * 1.8

    views = {
        "iso":   ((dist * 0.577, -dist * 0.577, dist * 0.577), (0, 0, 1)),
        "iso2":  ((-dist * 0.577, dist * 0.577, dist * 0.577), (0, 0, 1)),
        "front": ((0, -dist, 0), (0, 0, 1)),
        "top":   ((0, 0, dist), (0, 1, 0)),
        "side":  ((dist, 0, 0), (0, 0, 1)),
    }

    paths: list[Path] = []
    for name, (offset, up) in views.items():
        cam.position = tuple(f + o for f, o in zip(focal, offset))
        cam.focal_point = focal
        cam.view_up = up
        out = out_dir / f"iter_{iter_num:03d}{suffix}_{name}.png"
        engine.window.render_to_image().save(str(out))
        paths.append(out)
    return paths


def _render_sections(part, sections, out_dir: Path, stem: str) -> None:
    """[("X", 0), ...] 마다 단면 PNG. 실패해도 모델 실행은 막지 않는다."""
    for item in sections:
        name = f"{item!r}"
        try:
            from models._lib.check import render_section

            axis, at = item
            name = f"{axis.upper()}={at:g}"
            png = render_section(part, axis, at, out_dir / f"{stem}_sec_{axis.upper()}{at:g}.png")
            print(f"  png:    {png}")
        except Exception as e:
            print(f"  section {name}: failed ({type(e).__name__}: {e})")


def _report_numbers(measure_name: str, target, audit_name: str, json_path: Path,
                    expect_solids: int | None = None) -> None:
    """형상을 재고 점검해서 출력하고 JSON 으로 남긴다. 실패해도 모델 실행은 막지 않는다."""
    data = {}
    try:
        from models._lib import measure

        data = getattr(measure, measure_name)(target)
        for line in measure.format_summary(data).splitlines():
            print(f"  measure: {line}")
    except Exception as e:
        print(f"  measure: failed ({type(e).__name__}: {e})")
    try:
        from models._lib import check

        audit = data["audit"] = getattr(check, audit_name)(target, expect_solids=expect_solids)
        print(f"  audit:   {check.format_audit(audit)}")
        for line in audit["warnings"]:
            print(f"  !!! WARNING: {line}")
    except Exception as e:
        print(f"  audit:   failed ({type(e).__name__}: {e})")
    try:
        json_path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    except Exception as e:
        print(f"  json:    failed ({type(e).__name__}: {e})")


def finalize_iteration(part, *, suffix: str = "", iter_num: int | None = None,
                       project_dir: Path | None = None, show_in_viewer: bool = True,
                       sections=None, expect_solids: int | None = None) -> int:
    """모델 빌드 후 호출. iter 번호 반환.

    suffix 를 주면 `iter_007<suffix>.step` / `exports/<프로젝트명><suffix>.step` 로 간다
    (한 프로젝트에서 치수 변종을 여러 개 뽑을 때). 변종 여러 개를 한 iter 번호로 묶으려면
    `iter_num=` 을 직접 넘긴다 (예: `n = next_iter_number()` 로 받아서 각 변종에 전달).

    `sections=[("X", 0), ("Z", 5)]` 를 주면 그 평면에서 자른 `iter_007<suffix>_sec_X0.png` 도 만든다.
    솔리드가 여러 개인 게 맞으면 `expect_solids=` 로 개수를 알려 준다 (안 주면 1 개를 기대하고 경고).

    `show_in_viewer` 는 구 뷰어 시절 인자다. 넘기는 모델이 있어 받기만 하고 쓰지 않는다.
    """
    project_dir = project_dir or _caller_project_dir()
    project_name = project_dir.name

    intermediate_dir = project_dir / "intermediate"
    exports_dir = project_dir / "exports"
    intermediate_dir.mkdir(exist_ok=True)
    exports_dir.mkdir(exist_ok=True)

    if iter_num is None:
        iter_num = _next_iter_number(intermediate_dir)
    iter_step = intermediate_dir / f"iter_{iter_num:03d}{suffix}.step"

    export_step(part, str(iter_step))
    final_step = exports_dir / f"{project_name}{suffix}.step"
    final_step.write_bytes(iter_step.read_bytes())

    pngs = _render_four_views(iter_step, intermediate_dir, iter_num, suffix)

    print(f"[models] iter {iter_num:03d} done")
    print(f"  step:   {iter_step}")
    print(f"  final:  {final_step}")
    for p in pngs:
        print(f"  png:    {p}")
    _render_sections(part, sections or [], intermediate_dir, iter_step.stem)
    _report_numbers("measure", part, "audit_shape", iter_step.with_suffix(".json"), expect_solids)

    return iter_num


def next_iter_number(project_dir: Path | None = None) -> int:
    """다음 iter 번호. 변종 여러 개를 같은 번호로 묶을 때 미리 받아 둔다."""
    project_dir = project_dir or _caller_project_dir()
    return _next_iter_number(project_dir / "intermediate")


def finalize_mesh_iteration(stl: Path | str, *, suffix: str = "",
                            project_dir: Path | None = None) -> int:
    """**메시로 만든 모델**을 마무리한다. iter 번호 반환.

    build123d 로 솔리드를 쌓는 모델은 STEP 이 정본이지만, 온라인 STL 을 변형하거나
    등위면에서 뽑아내는 모델은 **처음부터 메시**다. 그걸 STEP 으로 내보내려면 삼각형마다
    B-rep 면을 만들어야 하는데, 그렇게 나온 파일은 아무 데서도 쓸 수 없다:

      - 뱀부랩 슬라이서가 로딩을 끝내지 못한다 (4 만 면 셸을 봉합·테셀레이션해야 한다).
        같은 모델의 STL 은 곧바로 열린다 — 실사용에서 확인했다.
      - 패널(danp.at/tools/modeling)의 STEP → STL 변환도 제한 시간을 넘긴다.
      - 파일이 103MB 로 STL(34MB)의 3 배다.

    그래서 메시 모델은 **STL 이 정본**이다. STEP 을 만들지 않는다.

    suffix 를 주면 `iter_007_<suffix>.stl` / `exports/<프로젝트명>_<suffix>.stl` 로 간다
    (한 프로젝트에서 치수 변종을 여러 개 뽑을 때).
    """
    project_dir = project_dir or _caller_project_dir()
    stl = Path(stl)

    intermediate_dir = project_dir / "intermediate"
    exports_dir = project_dir / "exports"
    intermediate_dir.mkdir(exist_ok=True)
    exports_dir.mkdir(exist_ok=True)

    iter_num = _next_iter_number(intermediate_dir)
    iter_stl = intermediate_dir / f"iter_{iter_num:03d}{suffix}.stl"
    iter_stl.write_bytes(stl.read_bytes())
    final_stl = exports_dir / f"{project_dir.name}{suffix}.stl"
    final_stl.write_bytes(iter_stl.read_bytes())

    pngs = _render_four_views(iter_stl, intermediate_dir, iter_num)

    print(f"[models] iter {iter_num:03d} done (mesh)")
    print(f"  stl:    {iter_stl}")
    print(f"  final:  {final_stl}")
    for p in pngs:
        print(f"  png:    {p}")
    _report_numbers("measure_mesh", iter_stl, "audit_file", iter_stl.with_suffix(".json"))
    return iter_num
