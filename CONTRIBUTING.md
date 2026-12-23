# 기여 안내

고장 난 동작을 재현하는 작고 독립적인 합성 Python 예제와 기대 결과를 준비하세요. 실제 사용자 프로젝트, 세션 로그, 인증 정보, 모델과 학습 산출물은 올리지 마세요. 취약점 재현에 비밀이 필요하면 공개 이슈에 첨부하지 마세요.

개발은 Linux에서 진행합니다. 시스템 Python 3.12, Node.js와 npm이 필요합니다. 0.21.0은 Node 26에서 검사했습니다. 잠금 파일에 맞는 개발 의존성을 준비한 뒤 다음 명령으로 검증합니다.

```bash
export QAGENT_CPU_ONLY=1 QAGENT_DISABLE_MODEL_EXECUTION=1 QAGENT_ALLOW_MODEL_EXECUTION=0
export CUDA_VISIBLE_DEVICES='' NVIDIA_VISIBLE_DEVICES=void HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python3 -B -m unittest discover -s tests
cd vscode
npm ci --ignore-scripts --no-audit --no-fund
npm test
npm run package
cd ..
python3 -B tools/product19.py
```

오프라인 설치에는 미리 채운 npm 캐시가 필요합니다. 기존 작업 공간과 분리한 새 사본을 사용하세요. 제품 소스의 빌드는 Python 소스를 내장하고 TypeScript를 컴파일합니다. 확장 동작을 바꿀 때 Webview와 설치 경계, 정적 설명을 바꿀 때 정상·오류·근거 부족 사례를 함께 확인하세요.

변경 이유, 재현 방법, 테스트 결과, 지원하지 않는 환경을 적어 주세요. [MIT](LICENSE)에 따라 공유할 수 있는 변경만 제출하세요.

수정 시 vscode/package.json, 잠금 파일의 두 버전, agent/version.py와 설치 문서, CHANGELOG의 첫 항목을 맞춥니다. 공개 저장소의 검증 워크플로는 읽기 전용이며 게시와 인증 키 설정을 수행하지 않습니다. 버그와 제안은 이슈 양식에 따라 합성 예제로 제출하세요.
