# 설치와 빌드 확인

## 오프라인 설치

1. 배포자가 제공한 SHA-256 목록의 출처를 확인한 다음 설치 파일이 있는 폴더에서 `sha256sum -c SHA256SUMS`를 실행합니다. 목록과 파일을 모두 받았을 때 사용하세요. 불일치가 있으면 설치를 중지합니다.
2. Linux에서 VS Code의 **Extensions: Install from VSIX**로 설치합니다. WSL을 사용한다면 원격 Linux 창을 열고 확장 목록에서 설치 대상이 WSL인지 확인합니다. 터미널에서 설치할 때는 같은 환경에서 `code --install-extension ./qagent-local-linux-x64-0.21.0.vsix`를 실행합니다.
3. 활동 표시줄에서 QAgent를 열고 **예제 프로젝트 열기 → 예제 열기**를 선택하세요. 신뢰하는 폴더에서는 [합성 프로젝트](../../examples/portfolio)도 직접 열 수 있습니다. **설치 상태 확인**에서 Python과 내장 엔진을 확인합니다. 일반 탐색에는 모델 파일과 API 키가 필요 없습니다. 격리가 지원되지 않는 경우 자동 시험이 제한됩니다.
4. [시연 순서](demo.md)에 따라 검색과 정적 설명으로 정상 동작을 확인합니다. 모델을 선택하지 않은 상태에서 생성이 차단되는 것은 정상 동작입니다. 고정 응답 시연은 별도 개발 환경에서만 준비합니다.

## 실행 권한

검색과 정적 설명에는 허용이 필요 없습니다. 사용자 모델을 쓸 때만 신뢰한 Linux 또는 WSL 창에서 명령 팔레트의 **QAgent: 모델 실행 허용**을 실행하고 범위를 확인합니다. **QAgent: 모델 실행 차단**으로 철회합니다. 사용자 설정 `qagentLocal.allowModelExecution`은 같은 호스트의 신뢰한 프로젝트에 적용됩니다. 모델 관리에서 사용자 설정을 열 수도 있습니다. 프로젝트 설정과 Webview 메시지에는 권한이 없습니다. 변경 시 기존 연결이 종료됩니다.

환경변수를 편집할 필요는 없습니다. 기존 방식은 사용자 값이 없고 확장 호스트가 시작할 때 `QAGENT_ALLOW_MODEL_EXECUTION=1`을 상속했을 때 허용합니다. 명시적 사용자 차단, `QAGENT_ALLOW_MODEL_EXECUTION=0`, `QAGENT_DISABLE_MODEL_EXECUTION=1`, `QAGENT_CPU_ONLY=1`, `QAGENT_DEV_FIXTURE=1`은 허용보다 우선합니다. CPU 전용 또는 모의 잠금은 사용자 설정으로 해제할 수 없습니다.

WSL에서는 Linux 확장 호스트의 사용자 설정을 확인하세요. 이미 실행 중인 창의 통합 터미널 설정은 호스트에 소급되지 않습니다. 환경의 기존 허용이 남아 있으면 사용자 설정을 기본값으로 초기화했을 때 다시 적용될 수 있으므로 명시적으로 차단하세요. 연결 초기화나 프로필 삭제만으로 전역 권한을 철회할 수 없습니다.

**모델 파일 선택**에서 소유한 GGUF와 백엔드를 구성하거나 **변경 · 삭제**에서 호환 서버 주소와 모델 ID를 지정합니다. 허용만으로 서버를 시작하지 않습니다. 외부 서비스는 전송 본문과 대상을 확인하고 매번 **한 번 전송**을 선택할 때만 사용합니다. 보낸 요청은 회수되지 않습니다. 공급자 요금이 발생할 수 있습니다.

## 내 컴퓨터의 모델

**실험적 기능** · 0.21.0에서 llama.cpp와 모델의 자동 설치는 모의 전송과 합성 파일로 검사했습니다. 실제 배포본의 자동 설치와 이 버전의 GPU 추론은 미검증입니다.

신뢰한 폴더에서 **내 컴퓨터에서 AI 실행 → 사양 확인 및 추천 설정**을 선택합니다. 실행 차단 중에는 먼저 위 절차로 권한을 확인하세요. 진단은 OS, WSL, CPU, RAM, 단일 NVIDIA GPU와 VRAM, 디스크, Python 및 설치 후보를 확인합니다. 모델 없이도 기본 분석을 계속할 수 있습니다.

1. 자동 설치 대상은 Ubuntu 24.04 x64, RTX 5090, CUDA 12.8 계열 런타임입니다. 드라이버와 시스템 라이브러리는 별도입니다. 실행 환경용 1 GiB를 확보하세요. [공식 b13435 배포본](https://github.com/ggml-org/llama.cpp/releases/tag/b13435)에서 Ubuntu CUDA 12.8 x64 압축 파일과 [공식 해시](https://github.com/ggml-org/llama.cpp/releases/expanded_assets/b13435)를 확인합니다. 승인 시 압축 파일과 필요한 실행 파일, 라이브러리, LICENSE를 검증합니다. 실패하면 임시 설치를 폐기합니다. 실행 환경은 처음부터 다시 시도합니다. 수동 설치 시 검증한 배포본을 별도 폴더에 풀고 공유 라이브러리를 함께 유지한 채 실행 파일을 선택하세요.
2. **설치 및 복구**에서 [고정 리비전](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/tree/3260a77d6f04ad2a5b227b1915b6a1d148140fad)의 분할 GGUF 두 개와 필요 공간을 확인합니다. 약 33.75 GiB와 설치 여유 공간이 필요합니다. 관리 폴더와 기본 캐시에서 파일을 찾아 재사용합니다. 다른 경로는 **내 GGUF 파일 선택**을 이용하세요. 사용자 제공 해시는 출처를 보증하지 않습니다.
3. 모델 전송 중 중단하면 완료된 범위를 보존합니다. 같은 메뉴에서 재개, 취소 또는 재시도합니다. 해시 불일치는 재시도 시 관리본을 격리합니다. 실측치가 생기면 속도와 남은 시간을 표시합니다. 합성 파일을 이용하는 **설치 연습**은 AI 기능을 활성화하지 않습니다.
4. 장치와 파일 조건이 맞으면 다시 진단하고 **추천 설정 사용**을 선택합니다. 문맥 16,384, GPU 요청 99, 스트리밍과 JSON Schema를 사용합니다. 실행에는 여유 VRAM 27,000 MiB와 RAM 11,000 MiB 등을 확인합니다. 다른 GPU 작업이 있으면 중지하고 기본 모드를 사용하세요. 프로필 수정에서 상세 설정을 바꿀 수 있습니다.
5. 저장 후 모델 관리에서 서버 시작을 승인합니다. 준비 상태와 실제 모델을 확인합니다. 다른 프로그램으로 시작한 서버는 **기존 모델 연결**에서 ID와 포트를 확인하고 **연결 검사**를 사용하세요. 원격 HTTPS는 실제 요청 전에 전송 내용을 확인하세요.

## 소스 재빌드

Ubuntu 24.04 x64의 Python 3.12, Node.js 26과 npm을 사용합니다. VSIX 사용자에게 Node.js는 필요 없습니다. 소스 ZIP을 빈 폴더에 풀고 실행합니다.

```sh
sha256sum -c SHA256SUMS
export QAGENT_CPU_ONLY=1 QAGENT_DISABLE_MODEL_EXECUTION=1 QAGENT_ALLOW_MODEL_EXECUTION=0
export CUDA_VISIBLE_DEVICES='' NVIDIA_VISIBLE_DEVICES=void
python3 -B -m unittest discover -s tests
cd vscode
npm ci --ignore-scripts --no-audit --no-fund
npm test
npm run package
cd ..
python3 -B tools/product19.py
```

잠금 파일에 필요한 npm 캐시가 있다면 npm ci에 --offline을 추가합니다. 패키징은 [VS Code 플랫폼과 사전 출시 설정](https://code.visualstudio.com/api/working-with-extensions/publishing-extension)에 따라 linux-x64와 --pre-release를 사용합니다. ZIP 시각 때문에 전체 해시가 바뀔 수 있어 각 항목도 대조하세요.

GitHub Releases에는 태그 v0.21.0과 [출시 설명](release.md), 소스 ZIP, VSIX, 두 소개 문서와 배포용 SHA256SUMS를 준비합니다. Marketplace에는 저장소의 main 브랜치 이미지와 링크를 확인한 뒤 같은 Pre-release VSIX를 사용합니다. 소개는 vscode/README.md에 있습니다. 위 명령은 원격 게시를 수행하지 않습니다.
