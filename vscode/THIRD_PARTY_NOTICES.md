# 제3자 구성 요소 안내

QAgent Local은 사용자 컴퓨터에 설치된 VS Code, Python 표준 라이브러리와 SQLite, 선택적 Git, Linux 격리 도구와 libseccomp를 사용합니다. Windows의 서명 확인에는 운영체제의 Windows PowerShell을 사용합니다. Python 실행 파일과 표준 라이브러리는 재배포하지 않습니다. 개발 전용 npm 패키지의 실행 모듈은 VSIX에 넣지 않습니다. 제3자 제품 이름은 필요한 호환 환경을 식별하기 위해 사용합니다.

- 선택적으로 연결하는 [llama.cpp](https://github.com/ggml-org/llama.cpp)는 MIT 라이선스입니다. 실행 파일과 공유 라이브러리를 재배포하지 않습니다.
- [Qwen4 원본](https://huggingface.co/Qwen/Qwen4-35B-A3B)과 [Unsloth GGUF](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF) 카드의 표기는 Apache-2.0입니다. 선택한 경우에만 배포처에서 직접 수신합니다. 가중치와 어댑터는 이 패키지에 포함되지 않습니다. 재배포 시 [Apache License 2.0 제4조](https://www.apache.org/licenses/LICENSE-2.0)에 따른 사본, 변경 표시, 권리 및 해당 NOTICE 고지 요건을 확인하세요.
- [개발 의존성 목록](https://github.com/cocopo11/qagent-local/blob/main/docs/public/components.md)에서 빌드 도구별 조건을 확인하세요. 자체 코드에는 MIT가 적용됩니다. Copyright (c) 2026 cocopo11. 모델, 별도 설치한 라이브러리 및 제공자 서비스에는 각 권리자의 조건이 적용됩니다.
