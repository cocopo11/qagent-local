"""Compare literal test expectations with independent public evidence, without running code."""
import ast
from collections import defaultdict
import re

from agent.review_checks import requirements
from agent.verification.project import protected_test


def literal(node):
    if isinstance(node, ast.Constant) and type(node.value) in (int, str, bool, type(None)):
        if type(node.value) is int and node.value.bit_length() > 256:
            return
        return (type(node.value), node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = literal(node.operand)
        if value and value[0] is int:
            return (int, -value[1] if isinstance(node.op, ast.USub) else value[1])


def assertions(tree):
    """Only bind explicit top-level imports and simple equality assertions."""
    names = defaultdict(list)
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and not stmt.level and stmt.module:
            for alias in stmt.names:
                names[alias.asname or alias.name].append((stmt.module, alias.name))
        elif isinstance(stmt, ast.Import):
            for alias in stmt.names:
                names[alias.asname or alias.name].append((alias.name, None))
    shadowed = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    shadowed.update(n.arg for n in ast.walk(tree) if isinstance(n, ast.arg))
    shadowed.update(n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef)))
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == 'assertEqual' and len(node.args) in (2, 3)):
            pair = node.args[:2]
        elif isinstance(node, ast.Assert) and isinstance(node.test, ast.Compare) and (
                len(node.test.ops) == 1 and isinstance(node.test.ops[0], ast.Eq)):
            pair = (node.test.left, node.test.comparators[0])
        else:
            continue
        for call, expected in (pair, pair[::-1]):
            if not isinstance(call, ast.Call) or call.keywords or len(call.args) != 1:
                continue
            fn = call.func
            member = None
            if isinstance(fn, ast.Attribute):
                fn, member = fn.value, fn.attr
            if not isinstance(fn, ast.Name) or fn.id in shadowed or len(names[fn.id]) != 1:
                continue
            module, symbol = names[fn.id][0]
            x, y = literal(call.args[0]), literal(expected)
            if x and y and bool(member) != bool(symbol):
                yield (module, member or symbol), x, y, node.lineno


def compare_expectations(original, generated, request):
    from .validate import module
    # No return expressions from the implementation or from the proposal are oracles.
    sources = defaultdict(list)
    examples = defaultdict(list)
    pending = []
    for path, body in original.items():
        try:
            tree = ast.parse(body)
        except (SyntaxError, ValueError, RecursionError):
            continue
        if protected_test(path):
            for key, x, y, line in assertions(tree):
                examples[key, x].append((y, f'{path}:{line}'))
        else:
            for fn in tree.body:
                if isinstance(fn, ast.FunctionDef) and not fn.decorator_list and len(fn.args.args) == 1:
                    sources[module(path), fn.name].append((requirements(ast.get_docstring(fn) or ''), f'{path}:{fn.lineno}'))
    for path, body in generated.items():
        if protected_test(path):
            try:
                pending.extend((k, x, y, f'{path}:{line}') for k, x, y, line in assertions(ast.parse(body)))
            except (SyntaxError, ValueError, RecursionError):
                continue
    explicit = [requirements(re.sub(r'^\s*(?:공개\s*)?계약\s*[:：]\s*', '', s)) for s in request.splitlines()]
    conflicts = []
    checked = 0
    for key, x, y, where in pending:
        rules = sources[key] if len(sources[key]) == 1 else []
        if len(sources) == 1 and rules:
            rules = rules + [(r, '요청 계약') for r in explicit]
        refs = list(examples[key, x])
        for rule, label in rules:
            if 'delta' in rule and x[0] is int:
                refs.append(((int, x[1] + next(iter(rule['delta']))), label))
            if 'absent' in rule and x[0] is str:
                raw = x[1]
                if ':' not in raw or rule.get('suffix'):
                    value = raw.partition(':')[2] if ':' in raw or 'empty' in rule['absent'] else raw
                    refs.append(((str, value), label))
        seen = {val for val, _ in refs}
        if seen and (len(seen) != 1 or y not in seen):
            conflicts.append(f'{where} {key[1]} 기대값 충돌 · '+', '.join(label for _, label in refs[:4]))
        elif seen:
            checked += 1
    return conflicts, f'생성 테스트 · 독립 근거와 일치한 단순 비교 {checked}/{len(pending)}건 · 그 외 기대값과 동작은 미검증'
