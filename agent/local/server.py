def unavailable(*args,**kwargs):
    raise RuntimeError("연구용 서버는 별도 개발 엔진에서만 사용할 수 있습니다.")
control=request=unavailable
