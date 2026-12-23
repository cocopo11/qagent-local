# QAgent Local

**이 조건을 지우면 결과가 어떻게 바뀔까요?** Python 코드의 구현 이유를 한국어로 읽고 파일과 줄 번호에서 근거를 확인하세요. 0.21.0 Pre-release는 Linux x64와 WSL2의 Linux 확장 호스트용입니다.

## 프로젝트 없이 첫 설명 보기

1. 활동 표시줄에서 **QAgent**를 열고 기본 모드의 **예제 프로젝트 열기**를 누릅니다.
2. **예제 열기**를 승인하면 양수만 더해 5가 되는 과정을 보여 줍니다. 임시 사본을 사용하며 작업 폴더를 변경하지 않습니다.
3. **여러 파일의 중복 처리 보기**를 선택한 뒤 중복도 세도록 변경한 사본을 비교합니다. 2에서 3으로 달라진 이유를 코드에서 확인하세요.

![한국어 시작 화면](https://raw.githubusercontent.com/cocopo11/qagent-local/main/docs/public/start.png)

*WSL2 Ubuntu의 Linux용 VS Code에서 0.21.0을 설치해 캡처한 시작 화면입니다.*

## 내 코드에 사용하기

신뢰하는 폴더에서 저장한 Python 함수를 우클릭하고 **왜 이렇게 구현했나요?**를 선택하세요.

- **모델 없이 바로 시작**으로 검색, 호출 관계, 변경 영향과 Explain Why를 이용합니다. 기본 모드는 오프라인에서 작동합니다. 동적 호출과 복잡한 계산에는 한계가 있습니다.
- **내 컴퓨터에서 AI 실행**으로 장치와 공간을 진단하고 조건이 맞으면 설치를 승인합니다. 모델 연결 후 질문과 후속 대화, 지원 형식에 따라 리뷰, 코드 생성, 수정, 리팩토링, 테스트 생성을 이용할 수 있습니다.
- **기존 모델 연결**에서 보유한 GGUF와 신뢰하는 llama-server를 지정하거나 호환 서버를 연결합니다. 분할 파일은 첫 조각을 선택하세요.

![구현 이유와 계산 과정](https://raw.githubusercontent.com/cocopo11/qagent-local/main/docs/public/why.png)

![VS Code에서 예제의 중복 처리 변경 전후 확인](https://raw.githubusercontent.com/cocopo11/qagent-local/main/docs/public/diff.png)

*위 화면은 모델 없이 실행한 정적 분석과 예제의 읽기 전용 Diff입니다. 예제에서 중복을 허용하면 합계가 2에서 3이 됩니다.*

수정은 Diff를 읽고 격리 테스트와 기존 테스트 결과를 확인한 후 직접 승인합니다. 적용 후 Undo로 복원할 수 있습니다. 모델 답변과 생성 테스트에는 오류가 있을 수 있습니다. 독립 근거가 없는 기대값은 직접 검토하세요.

## 설치와 환경

VS Code 1.96 이상, Linux x64, 시스템 Python 3.12 또는 3.13과 SQLite FTS5가 필요합니다. Windows에서는 [WSL 창 열기](https://code.visualstudio.com/docs/remote/wsl)를 먼저 진행하세요. 확장 목록에서 **QAgent Local**의 Pre-release를 선택하거나 **VSIX에서 설치**로 `qagent-local-linux-x64-0.21.0.vsix`를 선택합니다. Git 이력에는 Git이 필요하며 Linux 격리가 차단된 환경에서는 테스트가 제한됩니다.

모델과 실행 파일은 별도입니다. 로컬 고사양 설정은 Ubuntu 24.04 x64, RTX 5090, CUDA 12.8 환경의 Qwen4-35B-A3B UD-Q4_K_XL(약 33.75 GiB)을 기준으로 합니다. 드라이버와 시스템 라이브러리는 별도 준비가 필요합니다. 다른 하드웨어에서의 동작은 보장하지 않습니다. [설치와 복구 안내](https://github.com/cocopo11/qagent-local/blob/main/docs/public/offline.md)

**실험적 기능** · 0.21.0에서 llama.cpp와 모델의 자동 설치는 모의 전송과 합성 파일로 검사했습니다. 실제 배포본의 자동 설치와 이 버전의 GPU 추론은 미검증입니다.

## 개인정보와 비용

사용자 컴퓨터에서 실행하며 개발자 서버나 유료 가입이 필요 없습니다. 로컬 색인, 백업, 선택한 대화 기록에 코드가 남을 수 있습니다. 다운로드는 확인 후 시작합니다. 명령 팔레트의 **QAgent: 모델 실행 허용**은 같은 호스트의 신뢰한 프로젝트에 적용됩니다. **QAgent: 모델 실행 차단**으로 철회합니다. 사용자 설정 `qagentLocal.allowModelExecution`과 기존 환경 설정 `QAGENT_ALLOW_MODEL_EXECUTION`보다 강제 차단 정책이 우선합니다.

고급 설정에서 외부 API를 선택하면 비용이 발생할 수 있습니다. 전송할 본문과 대상을 매번 확인하세요. 전송된 내용에는 해당 제공자의 정책이 적용됩니다.

[변경 이력](https://github.com/cocopo11/qagent-local/blob/main/CHANGELOG.md) · [지원](https://github.com/cocopo11/qagent-local/blob/main/SUPPORT.md) · [GitHub Issues](https://github.com/cocopo11/qagent-local/issues) · [MIT](https://github.com/cocopo11/qagent-local/blob/main/LICENSE) · [제3자 고지](https://github.com/cocopo11/qagent-local/blob/main/vscode/THIRD_PARTY_NOTICES.md)
