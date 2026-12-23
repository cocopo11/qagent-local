# QAgent Local v0.21.0 · Pre-release

Python 코드에서 한 조건이 결과를 어떻게 바꾸는지 직접 확인해 보세요. **QAgent → 예제 프로젝트 열기 → 예제 열기**로 시작합니다. 별도 프로젝트나 AI 모델 없이 임시 예제에서 계산과 호출 관계, 중복 처리 변경 전후를 확인할 수 있습니다.

- 한국어 시작 화면에서 기본 분석, 내 컴퓨터에서 AI 실행, 기존 모델 연결을 선택합니다.
- 승인 후 장치와 설치 공간을 진단합니다. 지원하는 고사양 환경에서 고정된 실행 환경과 분할 GGUF의 설치를 돕습니다.
- 생성 테스트의 단순 기대값을 공개 계약과 대조하고, Explain Why의 요청 길이와 파일 인용을 검사합니다.
- VS Code 종료 시 해제된 진단 목록을 다시 참조하는 문제를 수정했습니다.

## 설치와 업그레이드

Linux x64 또는 WSL2의 Linux 창에서 VS Code 1.96 이상, 시스템 Python 3.12 또는 3.13과 SQLite FTS5가 필요합니다. **VSIX에서 설치**로 `qagent-local-linux-x64-0.21.0.vsix`를 선택하거나 Marketplace에서 `qagent-lab.qagent-local`의 Pre-release를 선택하세요. 0.20.0을 사용했다면 새 창에서 기존 프로필과 실행 설정을 확인하세요. 관리 서버는 재시작 시 승인이 필요합니다.

직접 빌드하려면 `source-0.21.0.zip`과 [재빌드 안내](https://github.com/cocopo11/qagent-local/blob/main/docs/public/offline.md)를 이용합니다. 배포 파일을 모두 받은 폴더에서 `sha256sum -c SHA256SUMS`로 검증할 수 있습니다. 해시 목록의 출처도 확인하세요.

생성·리뷰·수정은 사용자가 연결한 모델이 필요합니다. 가중치, 어댑터와 llama.cpp는 패키지에 없습니다. AI 설명과 테스트의 정확성을 직접 확인하세요.

**실험적 기능** · 0.21.0에서 llama.cpp와 모델의 자동 설치는 모의 전송과 합성 파일로 검사했습니다. 실제 배포본의 자동 설치와 이 버전의 GPU 추론은 미검증입니다.

[변경 이력](https://github.com/cocopo11/qagent-local/blob/main/CHANGELOG.md) · [지원](https://github.com/cocopo11/qagent-local/blob/main/SUPPORT.md) · [MIT](https://github.com/cocopo11/qagent-local/blob/main/LICENSE)
