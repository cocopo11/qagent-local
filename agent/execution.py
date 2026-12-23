"""프로세스별 모델 실행 정책. 외부 설정 또는 프로젝트 파일을 읽지 않는다."""
import os


class ExecutionDisabled(RuntimeError):
    """가중치·장치·모델 서비스에 접근하기 전 거부한다."""


def allowed():
    return (os.environ.get('QAGENT_CPU_ONLY') != '1' and
            os.environ.get('QAGENT_DISABLE_MODEL_EXECUTION', '0') == '0' and
            not fixture() and
            os.environ.get('QAGENT_ALLOW_MODEL_EXECUTION') == '1')


def fixture():
    return os.environ.get('QAGENT_DEV_FIXTURE') == '1'


def policy():
    disabled = os.environ.get('QAGENT_CPU_ONLY') == '1' or os.environ.get('QAGENT_DISABLE_MODEL_EXECUTION', '0') != '0'
    reason = ('QAGENT_DISABLE_MODEL_EXECUTION 설정으로 모델 실행이 차단되었습니다.' if disabled
              else '모델 실행은 기본적으로 꺼져 있습니다. 별도 실행 허용이 필요합니다.')
    return dict(execution_allowed=allowed(), execution_reason='' if allowed() else reason,
                mode='explicit' if allowed() else 'offline')


def require_execution():
    if not allowed():
        raise ExecutionDisabled(policy()['execution_reason'])
