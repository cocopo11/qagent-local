def protected(path):
    return path.startswith(('tests/','agent/diagnostics/','agent/corpus/','agent/study/')) or path in {
        'build.py','agent/validation_v1.py','agent/local/bench.py','agent/local/longbench.py'}
