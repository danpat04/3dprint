"""회귀 검사: 모든 모델을 돌려 형상의 수치 지문을 남기고, 두 시점의 지문을 비교한다.

    uv run python -m models._lib.regress snapshot --out a.json [--only 커피] [--jobs 4] [--timeout 300]
    uv run python -m models._lib.regress compare a.json b.json

라이브러리(build123d 등)를 올리기 전후로 snapshot 을 떠서 compare 하면, 깨진 모델과 조용히
모양이 바뀐 모델이 나온다. 다른 점이 하나라도 있으면 compare 의 종료 코드는 1 이다.

**프로젝트 폴더에는 아무것도 쓰지 않는다.** 모델마다 `models/` 의 사본(모든 .py + 공용
_assets + 그 프로젝트의 파일, 단 intermediate/ exports/ 는 빈 폴더)을 임시 폴더에 만들고 거기서
따로 띄운 프로세스로 `python -m` 과 똑같이 실행한다. 모델이 무엇을 쓰든 사본에 쓰이고 버려진다.

형상은 넘겨받는 지점에서 잡는다. 모델을 import 하기 전에 다음을 바꿔 끼운다:
  - models._lib.iter 의 finalize_iteration / finalize_mesh_iteration / next_iter_number → 기록만
  - build123d 의 export_step / export_stl / export_brep / export_gltf → 기록 후 사본에 실제로 저장
    (방금 저장한 STL 을 다시 읽는 모델이 있다)
  - f3d → 아무것도 하지 않는 대역 (렌더는 지문과 무관하고 느리다)
그 밖의 방법으로 만든 .stl (trimesh export 등)은 실행이 끝난 뒤 사본에서 찾아 메시로 잰다.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import datetime
import importlib.metadata
import inspect
import json
import os
import platform
import re
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
import types
import unicodedata
from pathlib import Path

MODELS = Path(__file__).resolve().parent.parent
ROOT = MODELS.parent
EXCLUDE_DIRS = {"_lib", "_drafts", "__pycache__"}
OUTPUT_DIRS = {"intermediate", "exports"}
FAILED = {"error", "timeout"}


# ---------------------------------------------------------------- 자식 프로세스: 모델 하나 실행

class _FakeF3d:
    """f3d 대역. 무엇을 부르든 자기 자신을 돌려주고, 카메라 좌표만 숫자를 준다."""

    position = (1.0, 1.0, 1.0)
    focal_point = (0.0, 0.0, 0.0)

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return _FakeF3d()

    def __call__(self, *args, **kwargs):
        return self

    def __setitem__(self, key, value):
        pass

    def __getitem__(self, key):
        return self


class _Recorder:
    def __init__(self, sandbox: Path):
        self.sandbox = sandbox
        self.shapes: list[dict] = []
        self.files: set[Path] = set()      # 이미 잰 결과 파일
        self._seen = collections.Counter()

    def add(self, kind: str, label: str, source: str, data: dict):
        base = f"{source}:{kind}:{label}"
        key = f"{base}#{self._seen[base]}"
        self._seen[base] += 1
        self.shapes.append({"key": key, "kind": kind, "label": label, "source": source, **data})

    def _caller(self) -> Path:
        return Path(inspect.stack()[2].filename).resolve()

    def _rel(self, path: Path) -> str:
        try:
            return path.relative_to(self.sandbox).as_posix()
        except ValueError:
            return path.name

    def install(self):
        import build123d
        from models._lib import iter as iter_mod
        from models._lib.measure import measure, measure_mesh

        def project_of(caller, project_dir):
            project = Path(project_dir) if project_dir else caller.parent
            for name in OUTPUT_DIRS:       # 원래 함수가 만들어 주던 폴더
                (project / name).mkdir(exist_ok=True)

        def finalize_iteration(part, *, suffix="", iter_num=None, project_dir=None, **_):
            caller = self._caller()
            project_of(caller, project_dir)
            self.add("finalize", suffix, self._rel(caller), measure(part))
            return 1 if iter_num is None else iter_num

        def finalize_mesh_iteration(stl, *, suffix="", project_dir=None):
            caller = self._caller()
            project_of(caller, project_dir)
            stl = Path(stl).resolve(strict=True)
            self.files.add(stl)
            self.add("finalize_mesh", suffix, self._rel(caller), measure_mesh(stl))
            return 1

        iter_mod.finalize_iteration = finalize_iteration
        iter_mod.finalize_mesh_iteration = finalize_mesh_iteration
        iter_mod.next_iter_number = lambda project_dir=None: 1

        def wrap(name, real):
            def export(to_export, file_path, *args, **kwargs):
                path = Path(os.fspath(file_path)).resolve()
                self.files.add(path)
                self.add(name, path.name, self._rel(self._caller()), measure(to_export))
                if path.is_relative_to(self.sandbox):
                    return real(to_export, file_path, *args, **kwargs)
                return True
            return export

        for name in ("export_step", "export_stl", "export_brep", "export_gltf"):
            real = getattr(build123d, name, None)
            if real is None:
                continue
            fake = wrap(name, real)
            for mod_name, mod in list(sys.modules.items()):
                if mod_name.split(".")[0] == "build123d" and getattr(mod, name, None) is real:
                    setattr(mod, name, fake)

        f3d = types.ModuleType("f3d")
        f3d.__getattr__ = lambda name: getattr(_FakeF3d(), name)
        sys.modules["f3d"] = f3d


def _is_plain_script(path: Path) -> bool:
    """work/ 안의 단독 스크립트. `models` 를 import 하지 않고 프로젝트 폴더 기준 상대 경로를 쓴다."""
    return path.parent.name == "work" and "models." not in path.read_text(encoding="utf-8")


def _scan(sandbox: Path) -> dict[Path, tuple[int, int]]:
    return {p: (st.st_size, st.st_mtime_ns)
            for p in sandbox.rglob("*")
            if "__pycache__" not in p.parts and p.is_file() and (st := p.stat())}


def _child(module: str, out: Path) -> None:
    """cwd = 사본의 루트. 이 파일도 사본 쪽 것이 실행된다."""
    sandbox = Path.cwd().resolve()
    path = sandbox / (module.replace(".", "/") + ".py")
    before = _scan(sandbox)
    rec = _Recorder(sandbox)
    result: dict = {"status": "ok"}
    try:
        rec.install()
        sys.argv = [str(path)]
        if _is_plain_script(path):
            os.chdir(path.parent.parent)
            sys.path.insert(0, str(path.parent))
            runpy.run_path(str(path), run_name="__main__")
        else:
            runpy.run_module(module, run_name="__main__", alter_sys=True)
    except SystemExit as e:
        if e.code not in (None, 0):
            result = {"status": "error", "error": f"SystemExit: {e.code}", "traceback": []}
    except BaseException as e:
        lines = traceback.format_exc().replace(str(sandbox) + "/", "").strip().splitlines()
        result = {"status": "error", "error": f"{type(e).__name__}: {e}".replace(str(sandbox) + "/", ""),
                  "traceback": lines[-12:]}

    from models._lib.measure import measure_mesh

    writes = sorted(p for p, st in _scan(sandbox).items() if before.get(p) != st)
    for p in writes:
        if p.suffix.lower() == ".stl" and p not in rec.files:
            rec.add("mesh_file", p.name, rec._rel(path), measure_mesh(p))
    if result["status"] == "ok" and not rec.shapes:
        result["status"] = "no-shape"
    result["shapes"] = rec.shapes
    # 가로챈 내보내기 말고 모델이 직접 쓴 파일. 평소 실행하면 프로젝트 폴더에 생긴다
    result["other_writes"] = [rec._rel(p) for p in writes if p not in rec.files]
    out.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- snapshot

def discover(only: str | None) -> list[Path]:
    """실행할 .py (models/ 기준 상대 경로)."""
    def norm(s):
        return unicodedata.normalize("NFC", s)

    found = []
    for p in sorted(MODELS.rglob("*.py")):
        rel = p.relative_to(MODELS)
        if p.name == "__init__.py" or EXCLUDE_DIRS & set(rel.parts):
            continue
        if only and norm(only) not in norm(_module_name(rel)) and norm(only) not in norm(rel.as_posix()):
            continue
        found.append(rel)
    return found


def _module_name(rel: Path) -> str:
    return ".".join(("models", *rel.with_suffix("").parts))


def _make_sandbox(sandbox: Path, rel: Path) -> None:
    project = MODELS.joinpath(*rel.parts[:min(2, len(rel.parts) - 1)])

    def ignore(folder, names):
        folder = Path(folder)
        if folder.name in OUTPUT_DIRS:
            return names                   # 빈 폴더만 만든다
        own = folder.is_relative_to(project) or folder.is_relative_to(MODELS / "_assets")
        return [n for n in names
                if n in ("__pycache__", "_drafts", "baseline")
                or (folder / n).is_file() and (n.endswith(".step") or not (own or n.endswith(".py")))]

    shutil.copytree(MODELS, sandbox / "models", ignore=ignore)


def _run_one(rel: Path, workdir: str, timeout: float) -> dict:
    module = _module_name(rel)
    record = {"module": module, "file": f"models/{rel.as_posix()}"}
    with tempfile.TemporaryDirectory(prefix="regress_", dir=workdir) as tmp:
        sandbox = Path(tmp).resolve() / "repo"
        out = Path(tmp) / "result.json"
        _make_sandbox(sandbox, rel)
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PYTHONHASHSEED": "0",
               "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "2"}
        env.pop("PYTHONPATH", None)
        start = time.monotonic()
        with open(Path(tmp) / "log.txt", "w+", encoding="utf-8", errors="replace") as log:
            proc = subprocess.Popen(
                [sys.executable, "-m", "models._lib.regress", "_child", module, str(out)],
                cwd=sandbox, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True)
            try:
                proc.wait(timeout)
                timed_out = False
            except subprocess.TimeoutExpired:
                timed_out = True
            finally:
                try:                       # 모델이 띄운 하위 프로세스까지
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
            duration = round(time.monotonic() - start, 2)
            log.seek(0)
            tail = log.read().splitlines()[-12:]
        if timed_out:
            result = {"status": "timeout", "error": f"timeout after {timeout:g}s", "traceback": tail, "shapes": []}
        elif out.exists():
            result = json.loads(out.read_text(encoding="utf-8"))
        else:                              # 커널이 죽은 경우 등
            result = {"status": "error", "error": f"process died, exit code {proc.returncode}",
                      "traceback": tail, "shapes": []}
    return {**record, "status": result.pop("status"), "duration": duration, **result}


def _metadata() -> dict:
    def git(*args):
        r = subprocess.run(["git", "--no-optional-locks", *args], cwd=ROOT, capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None

    pattern = re.compile(r"^(build123d|cadquery|ocp|trimesh|numpy|scipy|scikit-image|vtk|manifold)", re.I)
    packages = {d.metadata["Name"]: d.version for d in importlib.metadata.distributions()
                if pattern.match(d.metadata["Name"] or "")}
    return {
        "build123d": packages.get("build123d"),
        "packages": dict(sorted(packages.items())),
        "python": platform.python_version(),
        "date": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "git_commit": git("rev-parse", "HEAD"),
        "git_dirty": bool(git("status", "--porcelain", "--", "models")),
    }


def snapshot(args) -> int:
    rels = discover(args.only)
    print(f"{len(rels)} modules, {args.jobs} jobs, timeout {args.timeout:g}s")
    start = time.monotonic()
    records = []
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        futures = [pool.submit(_run_one, rel, args.workdir, args.timeout) for rel in rels]
        for i, fut in enumerate(concurrent.futures.as_completed(futures), 1):
            r = fut.result()
            records.append(r)
            extra = f"  {r['error']}" if r["status"] in FAILED else f"  {len(r['shapes'])} shapes"
            print(f"[{i}/{len(rels)}] {r['status']:<8} {r['duration']:6.1f}s  {r['module']}{extra}", flush=True)
    records.sort(key=lambda r: r["module"])
    meta = {**_metadata(), "wall_time": round(time.monotonic() - start, 1),
            "only": args.only, "timeout": args.timeout}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"meta": meta, "modules": records}, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8")
    counts = collections.Counter(r["status"] for r in records)
    print(f"\n{dict(counts)}, {sum(len(r['shapes']) for r in records)} shapes, {meta['wall_time']}s -> {out}")
    return 0


# ---------------------------------------------------------------- compare

TOPOLOGY = ("faces", "edges", "vertices", "triangles")
EXACT = ("type", "solids", "bodies", "is_valid", "is_watertight")


def _diff_shape(a: dict, b: dict, args) -> tuple[list[str], list[str]]:
    """(모양 차이, 면·모서리 개수만의 차이)"""
    shape, topo = [], []
    for field in EXACT + TOPOLOGY:
        if a.get(field) != b.get(field):
            (topo if field in TOPOLOGY else shape).append(f"{field} {a.get(field)} -> {b.get(field)}")
    for field in ("volume", "area"):
        x, y = a.get(field), b.get(field)
        if x is None or y is None:
            if x is not y:
                shape.append(f"{field} {x} -> {y}")
        elif abs(x - y) > max(args.tol_rel * max(abs(x), abs(y)), 1e-6):
            pct = f" ({(y - x) / x * 100:+.4f}%)" if x else ""
            shape.append(f"{field} {x:.4f} -> {y:.4f}{pct}")
    for field, tol in (("bbox_min", args.tol_bbox), ("bbox_max", args.tol_bbox), ("center", args.tol_center)):
        x, y = a.get(field), b.get(field)
        if x is None or y is None:
            if x is not y:
                shape.append(f"{field} {x} -> {y}")
        elif max(abs(p - q) for p, q in zip(x, y)) > tol:
            shape.append(f"{field} [{', '.join(f'{v:.4f}' for v in x)}] -> [{', '.join(f'{v:.4f}' for v in y)}]")
    return shape, topo


def compare(args) -> int:
    a, b = (json.loads(Path(p).read_text(encoding="utf-8")) for p in (args.a, args.b))
    for tag, path, data in (("A", args.a, a), ("B", args.b, b)):
        m = data["meta"]
        print(f"{tag}: {path}  build123d {m['build123d']}, {m['date']}, {len(data['modules'])} modules")
    ma, mb = ({r["module"]: r for r in d["modules"]} for d in (a, b))

    groups: dict[str, list[tuple[str, list[str]]]] = {k: [] for k in (
        "NEWLY FAILING", "FIXED", "STATUS CHANGED", "SHAPE CHANGED", "TOPOLOGY ONLY (face/edge counts)",
        "ONLY IN A", "ONLY IN B")}
    unchanged, still_failing = 0, []
    for name in sorted(ma.keys() | mb.keys()):
        ra, rb = ma.get(name), mb.get(name)
        if ra is None or rb is None:
            groups["ONLY IN B" if ra is None else "ONLY IN A"].append((name, []))
            continue
        sa, sb = ra["status"], rb["status"]
        if sa != sb:
            group = ("STATUS CHANGED" if (sa in FAILED) == (sb in FAILED)
                     else "NEWLY FAILING" if sb in FAILED else "FIXED")
            err = rb.get("error") or ra.get("error")
            groups[group].append((name, [f"{sa} -> {sb}"] + ([str(err).splitlines()[0]] if err else [])))
            continue
        if sa in FAILED:
            still_failing.append(name)
        ha, hb = ({s["key"]: s for s in r["shapes"]} for r in (ra, rb))
        shape, topo = [], []
        for key in list(ha) + [k for k in hb if k not in ha]:
            if key not in ha or key not in hb:
                shape.append(f"{key}: only in {'B' if key not in ha else 'A'}")
                continue
            ds, dt = _diff_shape(ha[key], hb[key], args)
            shape += [f"{key}: {d}" for d in ds]
            topo += [f"{key}: {d}" for d in dt]
        if shape:
            groups["SHAPE CHANGED"].append((name, shape + topo))
        elif topo:
            groups["TOPOLOGY ONLY (face/edge counts)"].append((name, topo))
        else:
            unchanged += 1

    for title, items in groups.items():
        if items:
            print(f"\n{title}: {len(items)}")
            for name, lines in items:
                print(f"  {name}")
                for line in lines:
                    print(f"      {line}")
    changed = sum(len(v) for v in groups.values())
    print(f"\nunchanged: {unchanged}" + (f" (of which failing in both: {len(still_failing)})" if still_failing else "")
          + f", different: {changed}")
    return 1 if changed else 0


def main() -> int:
    if len(sys.argv) == 4 and sys.argv[1] == "_child":
        _child(sys.argv[2], Path(sys.argv[3]))
        return 0
    ap = argparse.ArgumentParser(prog="models._lib.regress", description="모델 형상 회귀 검사")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("snapshot", help="모든 모델을 돌려 지문을 저장")
    s.add_argument("--out", required=True)
    s.add_argument("--only", help="모듈 이름/경로에 이 문자열이 든 것만")
    s.add_argument("--jobs", type=int, default=max(1, min(4, (os.cpu_count() or 1) // 4)))
    s.add_argument("--timeout", type=float, default=300.0, help="모듈당 초 (기본 300)")
    s.add_argument("--workdir", help="사본을 만들 임시 폴더 (기본: 시스템 임시 폴더)")
    s.set_defaults(fn=snapshot)
    c = sub.add_parser("compare", help="지문 두 개를 비교. 다르면 종료 코드 1")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--tol-rel", type=float, default=1e-4, help="부피·겉넓이 상대 오차 (기본 1e-4)")
    c.add_argument("--tol-bbox", type=float, default=1e-3, help="경계 상자 절대 오차 mm (기본 1e-3)")
    c.add_argument("--tol-center", type=float, default=1e-3, help="무게중심 절대 오차 mm (기본 1e-3)")
    c.set_defaults(fn=compare)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
