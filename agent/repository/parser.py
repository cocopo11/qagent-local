"""Python AST에서 확인된 위치와 표기만 수집한다. 이름 해석은 graph에서 수행한다."""
import ast
from collections import Counter
from hashlib import sha256
from pathlib import PurePosixPath
import warnings


def module_name(path):
    parts = list(PurePosixPath(path).with_suffix('').parts)
    if len(parts) > 1 and parts[0] == 'src':
        parts.pop(0)
    if len(parts) > 1 and parts[-1] == '__init__':
        parts.pop()
    return '.'.join(parts)


def dotted(expr):
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        left = dotted(expr.value)
        return left+'.'+expr.attr if left else ''
    return ''


def render(expr):
    return ast.unparse(expr) if expr is not None else None


def parameters(args):
    values = []
    positional = args.posonlyargs + args.args
    defaults = [None]*(len(positional)-len(args.defaults)) + args.defaults

    def add(arg, kind, default=None):
        if arg:
            values.append(dict(name=arg.arg, kind=kind, annotation=render(arg.annotation), default=render(default)))
    for arg, default in zip(positional, defaults):
        add(arg, '위치 전용' if arg in args.posonlyargs else '일반', default)
    add(args.vararg, '가변 위치')
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        add(arg, '키워드 전용', default)
    add(args.kwarg, '가변 키워드')
    return values


class PythonFacts(ast.NodeVisitor):
    def __init__(self, repo, path, body):
        self.repo = repo
        self.path = path
        self.module = module_name(path)
        self.symbols = []
        self.edges = []
        self.occurrences = Counter()
        self.parents = []
        self.entry = False
        self.error = None
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', SyntaxWarning)
                warnings.simplefilter('ignore', DeprecationWarning)
                tree = ast.parse(body, filename=path)
            self.parents.append(self.symbol(tree, self.module, 'module', end=max(1, len(body.splitlines()))))
            self.visit(tree)
        except (SyntaxError, RecursionError, ValueError, OverflowError) as error:
            self.symbols.clear()
            self.edges.clear()
            self.error = f'{type(error).__name__} (행 {getattr(error, "lineno", None) or "미상"})'

    def symbol(self, node, name, kind, signature='', end=None, **extra):
        parent = self.parents[-1] if self.parents else None
        qualified = parent['qualified']+'.'+name if parent else name
        key = (kind, qualified)
        self.occurrences[key] += 1
        identity = [self.repo, self.path, kind, qualified, str(self.occurrences[key])]
        decorators = getattr(node, 'decorator_list', [])
        row = dict(id=sha256('\0'.join(identity).encode()).hexdigest(), name=name, qualified=qualified,
                   kind=kind, parent=parent['id'] if parent else None,
                   start=min([getattr(node, 'lineno', 1)] + [x.lineno for x in decorators]),
                   end=end or node.end_lineno, signature=signature,
                   docstring=ast.get_docstring(node, clean=False) if kind != 'global' else None,
                   detail=dict(decorators=list(map(render, decorators)), **extra))
        self.symbols.append(row)
        return row

    def edge(self, node, kind, name, module='', member='', alias='', level=0):
        self.edges.append(dict(owner=self.parents[-1]['id'], kind=kind, name=name,
                               line=node.lineno, col=node.col_offset, end=node.end_lineno,
                               module=module, member=member, alias=alias, level=level))

    def visit_ClassDef(self, node):
        bases = list(map(render, node.bases))
        sym = self.symbol(node, node.name, 'class', 'class '+node.name+'('+', '.join(bases)+')', bases=bases)
        self.parents.append(sym)
        for base in node.bases:
            self.edge(base, 'inherit', dotted(base) or render(base))
        for item in node.decorator_list + node.keywords + node.body:
            self.visit(item)
        self.parents.pop()

    def visit_FunctionDef(self, node):
        async_ = isinstance(node, ast.AsyncFunctionDef)
        kind = 'method' if self.parents[-1]['kind'] == 'class' else 'function'
        sig = ('async ' if async_ else '') + 'def '+node.name+'('+render(node.args)+')'
        returns = render(node.returns)
        if returns:
            sig += ' -> '+returns
        self.parents.append(self.symbol(node, node.name, kind, sig, asynchronous=async_,
                                        parameters=parameters(node.args), returns=returns,
                                        method_type=next((d.id for d in node.decorator_list
                                            if isinstance(d,ast.Name) and d.id in ('staticmethod','classmethod')),
                                            'instance' if kind=='method' else None)))
        self.generic_visit(node)
        self.parents.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Import(self, node):
        for a in node.names:
            self.edge(a, 'import', a.name, module=a.name, alias=a.asname or a.name.split('.')[0])

    def visit_ImportFrom(self, node):
        for a in node.names:
            self.edge(a, 'import', '.'*node.level + (node.module or '') +
                      ('.' if node.module else '') + a.name, node.module or '', a.name,
                      a.asname or a.name, node.level)

    def visit_Call(self, node):
        name = dotted(node.func)
        dynamic = '<동적 호출>' + ('.'+node.func.attr if isinstance(node.func, ast.Attribute) else '')
        self.edge(node, 'call', name or dynamic)
        if not name:
            self.visit(node.func)
        for item in node.args + node.keywords:
            self.visit(item)

    def visit_Attribute(self, node):
        name = dotted(node)
        if name and isinstance(node.ctx, ast.Load):
            self.edge(node, 'reference', name)
        else:
            self.generic_visit(node)

    def visit_Global(self, node):
        self.parents[-1]['detail'].setdefault('globals', []).extend(node.names)

    def visit_Nonlocal(self, node):
        self.parents[-1]['detail'].setdefault('nonlocals', []).extend(node.names)

    def visit_Name(self, node):
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.parents[-1]['detail'].setdefault('assigned', []).append(node.id)
        if isinstance(node.ctx, ast.Load):
            self.edge(node, 'reference', node.id)

    def visit_Assign(self, node):
        if len(self.parents) == 1:
            for target in node.targets:
                for part in ast.walk(target):
                    if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store):
                        self.symbol(node, part.id, 'global', part.id)
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if len(self.parents) == 1 and isinstance(node.target, ast.Name):
            self.symbol(node, node.target.id, 'global', node.target.id+': '+render(node.annotation))
        self.generic_visit(node)

    def visit_If(self, node):
        test = node.test
        if (len(self.parents) == 1 and isinstance(test, ast.Compare) and len(test.ops) == 1
                and isinstance(test.ops[0], ast.Eq) and dotted(test.left) == '__name__'
                and isinstance(test.comparators[0], ast.Constant) and test.comparators[0].value == '__main__'):
            self.entry = True
        self.generic_visit(node)
