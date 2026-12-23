# QAgent Local

**QAgent Local은 Python 코드가 어떻게 동작하는지 한국어로 설명해 주는 VS Code 확장 프로그램입니다.**

프로그래밍을 공부하면서 AI가 짠 코드를 볼 때마다 이런 의문이 들었습니다. **“AI가 짠 이 코드를 내가 이해할 수 있을까? 왜 이런 코드를 짠 걸까?”** 그 답을 코드 옆에서 바로 확인하고 싶어 QAgent를 만들었습니다.

[VS Code Marketplace](https://marketplace.visualstudio.com/items?itemName=qagent-lab.qagent-local) · [GitHub 다운로드](https://github.com/cocopo11/qagent-local/releases/tag/v0.21.12) · [설치 안내](docs/public/offline.md)

## 예제로 보는 코드 설명

[예제 함수](examples/portfolio/batch.py#L3-L5)에 `["a", None, "a", "b"]`를 넣으면 **2**가 나옵니다. `None`은 건너뛰고, `"a"`는 두 번 나와도 한 번만 세기 때문입니다.

[중복을 검사하는 조건](examples/portfolio/ledger.py#L2-L3)을 바꿔 두 번째 `"a"`도 세면 결과는 **3**이 됩니다. QAgent는 여러 파일에 흩어진 함수를 호출 순서대로 보여 주고, 결과에 영향을 준 코드로 안내합니다.

![VS Code에서 중복 처리 코드를 바꾸기 전과 후를 비교하고 왼쪽에서 계산 과정을 확인하는 화면](docs/public/diff.png)

## 설치하고 사용하기

**0.21.12 Pre-release**는 Windows 11 x64와 Linux x64를 지원합니다. VS Code 1.96 이상과 SQLite FTS5를 사용할 수 있는 Python이 필요합니다.

| VS Code를 연 환경 | 필요한 Python | 예제 프로젝트 열기에서 선택할 항목 |
| --- | --- | --- |
| Windows 11 x64 | [공식 Python](https://www.python.org/downloads/windows/) 3.12~3.14 x64 | 중복 처리와 호출 → 변경 전후 Diff |
| Linux x64 또는 [WSL2](https://code.visualstudio.com/docs/remote/wsl)의 Linux 창 | 시스템 Python 3.12 또는 3.13 | 예제 열기 → 여러 파일의 중복 처리 보기 → 중복도 세도록 바꿔 비교하기 |

**Windows에서는 WSL 없이 기본 분석과 코드 설명을 사용할 수 있습니다.** Python 격리 검사와 QAgent가 관리하는 GPU 실행에는 WSL2가 필요합니다. 실험용 CUDA 기능은 단일 RTX 5090과 지정된 GGUF 모델을 지원합니다. [Windows AI 사용 조건](docs/public/offline.md#win-ai)

1. VS Code 확장 탭에서 **QAgent Local**을 검색해 **Pre-release** 버전을 설치하세요.
2. 왼쪽 **QAgent → 예제 프로젝트 열기**를 누른 뒤 표에서 내 환경에 맞는 항목을 선택하세요.
3. 내 코드를 보려면 신뢰하는 프로젝트에서 Python 파일을 저장하세요. 함수를 우클릭해 **왜 이렇게 구현했나요?** 메뉴를 선택하면 설명과 함께 해당 줄로 이동하는 링크가 표시됩니다.

## AI 모델이 필요한가요?

**기본 기능은 AI 모델이나 API 키 없이 사용할 수 있습니다.**

| 사용 방식 | 할 수 있는 일 |
| --- | --- |
| 기본 모드 (오프라인) | 코드 검색, 함수 호출 순서와 계산 과정 확인, 변경 영향 분석 |
| [Windows 로컬 모델 연결 후](docs/public/offline.md#win-ai) | 함수 생성과 수정, 여러 파일 및 Git 변경 리뷰, 리뷰에서 인용한 줄 확인 |
| [Linux에서 호환 모델 연결 후](docs/public/offline.md#실행-권한) | 추가 질문, 코드 리뷰, 코드 생성과 수정, 리팩토링, 테스트 작성 |

모델이 제안한 수정안은 원본과 비교하고 별도 환경에서 테스트할 수 있습니다. **직접 승인해야 파일에 반영되며, 적용 후에도 되돌릴 수 있습니다.**

AI 모델은 확장에 포함되어 있지 않습니다. 외부 API를 쓰면 요청마다 전송할 내용을 승인해야 하며, 요금이 발생할 수 있습니다.

<details>
<summary>VSIX 파일로 직접 설치하기</summary>

[GitHub 릴리스](https://github.com/cocopo11/qagent-local/releases/tag/v0.21.12)에서 VS Code를 연 환경에 맞는 파일을 받으세요.

- Windows 11 x64에서는 `qagent-local-win32-x64-0.21.12.vsix`를 선택하세요.
- Linux x64 또는 WSL2의 Linux 창에서는 `qagent-local-linux-x64-0.21.12.vsix`를 선택하세요.

VS Code 확장 탭에서 **… → VSIX에서 설치**를 누르고 받은 파일을 선택하세요.

</details>

<details>
<summary>모델 학습과 성능 비교 결과 보기</summary>

### QLoRA 실험

Qwen4-35B-A3B를 QLoRA로 미세 조정하고 학습에 쓰지 않은 과제로 성능을 비교했습니다. 아래는 실험한 모델 중 C와 D의 결과입니다.

| 평가 항목 | 모델 C | 모델 D |
| --- | ---: | ---: |
| 코드 수정 후 테스트 통과 | 59/86 | 64/86 |
| 리팩토링 후 테스트 통과 | 8/12 | 11/12 |
| 설명 완성 및 핵심 결론 일치 | 79/108 | 37/108 |
| 테스트 코드 생성 성공 | 4/12 | 0/12 |

모델 D는 코드 수정에 더 자주 성공했지만 설명과 테스트 작성 성능이 떨어져 기본 모델로 채택하지 않았습니다. 설명은 AI의 도움을 받아 평가했으며 사람의 추가 검토가 필요합니다. [전체 실험 결과와 평가 방법](docs/public/experiments.md)

### 실제 로컬 추론

0.20.0에서 WSL2와 RTX 5090으로 Qwen4-35B-A3B 양자화 모델(UD-Q4_K_XL)을 실행했습니다. 위 실험의 어댑터는 사용하지 않았습니다.

- 요청 16건 중 15건을 완료했고 1건은 취소 기능을 확인하기 위해 중단했습니다.
- 완료한 요청의 평균 응답 시간은 0.85초였습니다. 측정 중 GPU 전체 메모리 사용량은 최대 26,479 MiB였습니다.
- 덧셈을 뺄셈으로 잘못 구현한 코드를 찾아 수정했습니다. 모델이 만든 테스트가 잘못된 계산 결과를 정답으로 처리한 사례도 있었습니다.

Windows 0.21.11에서는 RTX 5090으로 예제 3건을 리뷰했습니다. 한 답변이 4행의 호출을 3행으로 잘못 안내했습니다. 0.21.12에서는 저장해 둔 답변을 다시 넣어 원문과 대조한 결과, 실제 호출이 있는 4행을 찾았습니다. **0.21.12에서 전체 모델 다운로드와 GPU 추론은 새로 검증하지 않았습니다.** [버전별 검증 범위](docs/public/release.md)

</details>

## 더 알아보기

[3분 시연](docs/public/demo.md) · [동작 원리](docs/public/architecture.md) · [문제 해결](SUPPORT.md) · [변경 이력](CHANGELOG.md) · [기여 방법](CONTRIBUTING.md)

Copyright © 2026 cocopo11 · [MIT 라이선스](LICENSE) · [외부 도구 및 모델 라이선스](vscode/THIRD_PARTY_NOTICES.md)
