# models — 스펙 드리븐 자율 모델링 워크플로

이 디렉토리(`models/`)는 **사용자가 스펙(요구사항)을 정의하고, Claude가 처음부터 끝까지 모델링/검증을 자율 수행**하는 워크플로 영역입니다. 과거 협업 방식으로 만들던 모델(구 `legacy/`)은 모두 이 `models/` 로 이관 완료되어 `legacy/` 디렉토리는 제거되었습니다. 커피 관련은 `models/커피/`, 장난감은 `models/장난감/` 처럼 카테고리 하위에 모으기도 합니다.

## 디렉토리 구조

```
models/
  CLAUDE.md                    이 파일 (워크플로 정본)
  _lib/
    iter.py                    finalize_iteration() 헬퍼
    check.py                   간격·겹침·단면·출력 전 점검·PASS/FAIL (4 단계 검증)
    measure.py                 치수·부피·면 개수
    regress.py, baseline/      전 모델 회귀 검사 (의존성 올릴 때)
    selftest.py                check.py 자가 점검
  <project_name>/              각 모델링 프로젝트
    README.md                  스펙 + 진행 기록 + 최종 결과 문서
    model.py                   모델링 코드 (단일 파트)
    # 다중 파트일 경우:
    # body.py, handle.py ...
    # assembly.py              전체 조립 + finalize 호출
    intermediate/              iter 별 결과물 (.gitignore에 어차피 제외됨)
      iter_001.step
      iter_001_iso.png
      iter_001_front.png
      iter_001_top.png
      iter_001_side.png
      iter_001_sec_X0.png      sections= 를 줬을 때만
      iter_001.json            치수 + 점검 결과
      iter_002_*.{step,png}
      ...
    exports/
      <project_name>.step      최신 iter 결과 (덮어쓰기)
    images/                    완료 후 README에 임베드할 최종 이미지
```

## 작업 절차

### 1. 프로젝트 시작
사용자가 모델링 주제와 이름을 제시 (예: "커피 탬퍼 만들자, 이름은 coffee_tamper").
- `models/<snake_case_name>/` 디렉토리 생성
- 빈 `README.md` 생성 (스펙 섹션 골격만)

### 2. 스펙 작성 (대화 기반 반복)
README.md 를 사용자와 함께 채워나감. 권장 섹션:
- **목적/용도** — 무엇을 위한 모델인가
- **치수/제약** — 정확한 수치 (mm). 인터페이스(다른 파트와 결합하는 치수)는 명시
- **acceptance criteria** — 검증 가능한 형태 (예: "외경 30mm ± 0.1", "구멍 8개가 반경 10mm 원주에 등간격")
- **재료/공정 가정** — 3D 프린팅 전제 (오버행, 서포트, 톨러런스 등)
- **참고 이미지/도면** — 손스케치는 `models/<프로젝트>/refs/` 에 저장

### 3. 모델링
`model.py` 작성. **모든 모델 코드는 끝에서 `finalize_iteration()` 호출**:

```python
from build123d import BuildPart, Cylinder, ...
from models._lib.iter import finalize_iteration

with BuildPart() as part:
    # ... modeling ...
    pass

finalize_iteration(part.part)
```

`finalize_iteration` 동작:
1. 호출한 .py 파일의 디렉토리를 프로젝트 루트로 인식 (inspect 기반)
2. `intermediate/` 의 기존 `iter_NNN.*` 스캔 → 다음 번호 결정
3. `intermediate/iter_NNN.step` + 4방향 PNG (iso/front/top/side) 저장
4. `exports/<프로젝트명>.step` 덮어쓰기
5. `sections=[("X", 0), ("Z", 5)]` 를 주면 그 평면에서 자른 `iter_NNN_sec_X0.png` 도 저장
6. 치수(`measure:`)와 출력 전 점검(`audit:`)을 출력하고 `iter_NNN.json` 에 저장. 문제가 있으면
   `!!! WARNING` 줄이 나온다 (유효하지 않은 B-rep, 닫히지 않은 메시, 솔리드 수가 다름).
   솔리드가 여러 개인 게 맞으면 `expect_solids=` 로 개수를 알려 준다

뷰어로 밀어 넣는 `show()` 는 없다 — 확인은 패널에서 한다 (아래 5 단계).

다중 파트 프로젝트는 `body.py` 등 분리 + `assembly.py` 끝에서 `finalize_iteration(assembled_part)` 호출.

#### 메시로 만드는 모델은 STL 이 정본이다

온라인 STL 을 변형하거나 등위면에서 뽑아내는 모델은 **처음부터 메시**다. 그런 결과를
STEP 으로 내보내려면 삼각형마다 B-rep 면을 만들어야 하는데, 그렇게 나온 파일은
어디에도 쓸 수 없다:

- **뱀부랩 슬라이서가 로딩을 끝내지 못한다** (4 만 면 셸을 봉합·테셀레이션해야 한다).
  같은 모델의 STL 은 곧바로 열린다 — 실사용에서 확인했다 (`장난감/호박등_커버`)
- 패널의 STEP → STL 변환도 제한 시간(300 초)을 넘긴다
- 파일이 103MB 로 STL(34MB)의 3 배다

그래서 메시 모델은 `finalize_mesh_iteration(stl, suffix="")` 를 쓴다 — 번호·렌더·
`exports/` 는 똑같이 하고 **STEP 만 만들지 않는다.** 패널도 같은 이름의 `.stl` 이 있으면
그걸 먼저 쓴다.

솔리드를 쌓아 만드는 보통의 모델은 그대로 STEP 이 정본이다 (면이 수십 개라 문제없고,
치수·불린을 다시 다룰 수 있다).

### 4. 검증
모델 실행 후 Claude는 `intermediate/iter_NNN_*.png` 4장을 모두 Read 해서:
- 사용자가 명시한 acceptance criteria 가 시각적으로 충족되는지 확인
- 의도하지 않은 형상 결함(잘못된 위치 구멍, 누락된 feature, 꼬임 등) 점검
- 발견된 문제는 다음 iter 에서 수정

PNG 로 안 보이는 것은 `models/_lib/check.py` 로 잰다:
- **`!!! WARNING` 이 나오면 그냥 넘기지 않는다** — 고치거나, 의도한 것임을 확인한다
- **속이 있는 모델은 `sections=`** 로 단면을 뽑아 함께 Read. 넓이만 필요하면 `section(part, "Z", 5)["area"]`
- **수치로 된 acceptance criteria 는 `Checks`** 로 옮겨 실행할 때마다 PASS/FAIL 을 본다
- **결합하는 파트는 `clearance(a, b)`** (최소 거리, `apart` / `touching` / `interpenetrating`) 와
  `interference(a, b)` (겹친 부피와 위치). 앉는 면이 닿아 있으면 거리가 0 이라 옆 틈이 안 보인다 —
  빠지는 방향으로 조금 옮겨서 다시 잰다
- 이미 있는 파일은 `audit_file("….step")` / `audit_file("….stl")`

```python
from models._lib.check import Checks, clearance

c = Checks()
c.expect("외경", body.bounding_box().size.X, 30, tol=0.1)
c.expect("핀 옆 틈", clearance(Pos(0, 0, 0.5) * pin, body)["distance"], 0.15, tol=0.02)
c.expect("조립 상태 겹침 없음", clearance(pin, body)["overlap_volume"], 0)
finalize_iteration(Compound([body, pin]), sections=[("X", 0)], expect_solids=2)
c.report()                      # raise_on_fail=True 면 실패 시 멈춘다
```

### 5. 사용자 확인 → 피드백 → 다음 iter
사용자가 **`danp.at/tools/modeling` 패널**에서 결과 확인 → 피드백 제공 → Claude 가 `model.py` 수정 → 재실행 → iter_002 자동 생성.

세션에서 빌드한 뒤에는 `show_part` 를 불러 그 파트를 패널에 띄운다. 패널이 보여줄 수 있는 것은
`exports/` 의 파일이다 (`.stl` 이 있으면 그걸 쓰고, 없으면 `.step` 을 변환한다).

**iter 번호는 자동 증가. 사용자가 "iter 3" 처럼 번호로 참조하면 그 시점의 PNG/STEP을 확인.**

### 6. 종료 선언
사용자가 "완료" 선언 시:
1. 마지막 iter 의 4장 PNG 를 `images/` 로 복사 (또는 직접 `intermediate/` 참조해도 됨)
2. `README.md` 에 결과 이미지 임베드 (`![iso](images/iter_NNN_iso.png)` 등)
3. README 의 스펙 섹션이 최종 결과와 일치하는지 점검, 필요 시 갱신
4. `intermediate/` 정리는 **사용자에게 확인 후** 진행 (디버깅 흔적 보존 원할 수 있음)
5. `exports/<프로젝트명>.step` 유지

## 사전 조건 / 운영 메모

- **Python 실행**: 항상 `uv run` (예: `uv run python -m models.<프로젝트>.model`)
- **확인 경로**: `danp.at/tools/modeling` (도구 `modeler`, 저장소는 `~/workspace/modeler`).
  프로젝트마다 Claude 세션이 하나 붙고, 저장소 전체가 `/workspace` 에 마운트되며 작업 위치는 그 모델 폴더다.
  세션에서는 `cd /workspace && python -m models.<프로젝트>.<파일>`, 터미널에서는 `uv run python -m ...`.
  구 ocp_vscode 뷰어(`localhost:3939`)는 쓰지 않는다 — `ocp-vscode` 의존성과 `show()` 호출도 제거했다
- **`.gitignore`**: `*.step`, `*.stl`, `*.npz`, `exports/`, `intermediate/` 는 루트 `.gitignore` 에 제외 (재생성 가능). 오래 걸리는 중간 계산을 캐시하는 프로젝트는 보조 스크립트와 캐시를 `work/` 에 둔다 — **스크립트(.py)는 git 에 남고** 캐시(`.npz`)만 빠진다. git 에 남는 결과물은 `images/` 의 최종 PNG + `model.py` 소스. `uv.lock` 은 의존성 재현성 위해 커밋됨
- **f3d 렌더 옵션**: scene up=+Z, AO+AA 활성화. 변경하려면 `_lib/iter.py` 수정

## 검증 한계 (Claude 가 못 보는 것)

숫자와 단면으로 확인되는 것: 치수·부피, 파트 사이 간격과 겹침, 내부 구조, B-rep 유효성, 메시 수밀.
**모델에 넣은 치수가 맞는지까지만** 알려 준다. 아래는 여전히 못 본다:

- **실제 끼움** — 모델의 간격 0.15 가 출력 후에도 0.15 는 아니다. 공차 값은 사용자에게 확인받고, 결과는 실물로 판단
- **움직이는 동작** — `clearance` 는 놓인 자세 하나만 본다. 회전·슬라이드는 자세를 바꿔 가며 재야 한다
- **오버행 / 서포트 / 얇은 벽** — 자동 점검이 없다. 단면 그림으로 짐작은 하되 최종 판단은 사용자와 슬라이서
- **메시 모델의 간격·단면** — `clearance` / `interference` / `section` 은 솔리드만 받는다

## build123d 0.14 주의

- **스케치에서 `fillet()` / `chamfer()` 를 한 번 한 뒤에는 꼭짓점을 다시 고른다.** 앞서 골라 둔 꼭짓점을 넘기면
  에러 없이 무시되고 필렛이 빠진다
- **비대칭 `chamfer(length, length2)` 에는 `reference=` 면을 준다.** 없으면 어느 쪽이 length 인지 정해지지 않는다
- Compound 의 `.volume` 은 안에 든 솔리드를 전부 더한다 (0.10 은 일부를 빠뜨렸다)
- `vtk` 는 더 이상 딸려 오지 않아 `pyproject.toml` 에 직접 넣었다
- **의존성을 올리기 전후에는 회귀 검사**: `uv run python -m models._lib.regress snapshot --out <json> --timeout 600` 을
  뜨고 `... regress compare models/_lib/baseline/build123d-0.14.0.json <json>` 으로 비교한다 (약 3~5 분).
  `uv run python -m models._lib.selftest` 도 함께 돌린다
