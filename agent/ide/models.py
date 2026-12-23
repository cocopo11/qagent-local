import re
from agent.terminal.cli import clean
from agent.local.server import unavailable as switch, unavailable as generate
from agent.execution import policy
def profile():
    return dict(policy(),ready=False,engine="offline",connection="연구용 외부 엔진 필요")
state=profile

class Visible:
    """청크 경계를 넘는 think 블록과 불완전한 태그를 화면에 흘리지 않는다."""
    def __init__(self):
        self.pending = ''
        self.depth = 0

    def feed(self, chunk):
        self.pending += chunk
        out = ''
        while self.pending:
            pos = self.pending.find('<')
            if pos != 0:
                part = self.pending if pos < 0 else self.pending[:pos]
                if not self.depth:
                    out += part
                self.pending = self.pending[len(part):]
                continue
            match = re.match(r'<(/?)(?:think|analysis|reasoning)\s*>', self.pending, re.I)
            if match:
                self.depth = max(0,self.depth+(-1 if match[1] else 1))
                self.pending = self.pending[match.end():]
            elif re.fullmatch(r'</?[a-z]*\s*', self.pending, re.I) and len(self.pending)<32:
                break
            else:
                if not self.depth:
                    out += '<'
                self.pending = self.pending[1:]
        return clean(out)
