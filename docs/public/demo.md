# 3분 시연

Windows에서는 **예제 프로젝트 열기 → 중복 처리와 호출 → 변경 전후 Diff**를 선택하세요. 저장한 파일의 변경을 설명하려면 **두 파일의 변경 설명**에서 기준과 변경 파일을 순서대로 고르세요. [Git 영역 비교와 리뷰](offline.md#win-review)에는 Git for Windows가 필요합니다. 아래 터미널 명령은 Linux용입니다.

**바로 체험** · QAgent에서 **예제 프로젝트 열기 → 예제 열기**를 선택하면 임시 예제를 실제로 분석합니다. 합계 5를 확인한 뒤 여러 파일의 중복 처리 보기와 변경 비교를 차례로 누르세요. 다음은 같은 예제를 직접 탐색하는 방법입니다.

## 0분부터 1분까지 · 입력을 따라가기

[합성 예제](../../examples/portfolio)를 새 폴더에 복사해 엽니다. 기본 오프라인으로 진행합니다. 색인을 갱신하고 호출 관계에서 `reserve`를 찾습니다. batch.py의 count 안에서 **구현 이유**로 다음을 묻습니다.

> count(["a", None, "a", "b"])의 결과와 그렇게 계산되는 이유는 무엇인가?

접수.py는 None을 제외합니다. ledger.py의 집합은 중복된 a를 걸러 결과가 2입니다. **상세 근거와 대안**에서 ledger.py로 이동합니다. 복사본의 중복 분기만 True로 바꾸고 저장한 뒤 이전 설명이 만료되는지 확인합니다. 다시 질문하면 합계가 3이 됩니다. 변경을 되돌립니다.

## 1분부터 2분까지 · 조건과 상태

balance.py에서 `sumpos([2,-1,3])의 계산 과정을 보여 주세요`라고 요청합니다. 0에서 2로 바뀌고 음수는 건너뜁니다. 합계 5의 근거 줄을 따라가고, 설명 수준을 심화로 바꿉니다. 정적 계산이라는 점을 관객에게 짚어 주세요.

## 2분부터 3분까지 · 고정 응답으로 수정 흐름 보기

개발용 터미널에서 [CPU 전용 변수](../../CONTRIBUTING.md)를 설정하고 저장소 루트에서 아래 명령을 사용합니다. 임시 프로필에 신뢰하는 VSIX를 설치합니다. 시연용 표식이 있는 새 합성 프로젝트만 사용합니다.

```bash
sample=$(python3 -B tools/sample12.py)
profile=$(mktemp -d)
export QAGENT_DEV_FIXTURE=1 ELECTRON_DISABLE_GPU=1 LIBGL_ALWAYS_SOFTWARE=1
code --disable-gpu --user-data-dir "$profile/user" --extensions-dir "$profile/ext" --install-extension vscode/qagent-local-linux-x64-0.21.12.vsix
code --disable-gpu --user-data-dir "$profile/user" --extensions-dir "$profile/ext" "$sample"
```

상단 **시뮬레이션** 표시를 확인합니다. service.py에서 리뷰를 요청하고 `inc(4)`의 기대 5와 구현 결과 3을 비교합니다. 함수를 선택한 뒤 **수정 제안**에 “실패 예제 · 증가 함수를 수정해줘”를 입력합니다. 격리 시험 실패를 확인하고 자동 수정 후 새 Diff에서 +1을 확인합니다. 직접 승인 후 적용하고 되돌립니다. 질문과 제안은 고정 응답이며 검사, 편집, 승인과 복구는 실제 설치본의 동작입니다.

시연 후 해당 창을 닫고 전용 터미널을 종료합니다. 실제 모델 시연은 이 시나리오에서 다루지 않습니다.
