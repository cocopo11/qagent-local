"""모델이 작성한 Python을 실행하지 않고 요구 계약과 대조한다."""
import ast
from collections import Counter
import re
import unittest

FUNCTION=(ast.FunctionDef,ast.AsyncFunctionDef)


def effective_body(node):
    body=node.body
    if ast.get_docstring(node) is not None:
        body=body[1:]
    return [s for s in body if not isinstance(s,ast.Pass) and not (
        isinstance(s,ast.Expr) and isinstance(s.value,ast.Constant))]


def assertion(node):
    for n in scoped_nodes(node):
        if isinstance(n,ast.Assert) and not isinstance(n.test,ast.Constant):
            if isinstance(n.test,ast.Compare) and all(isinstance(x,ast.Constant) for x in [n.test.left,*n.test.comparators]):
                continue
            return True
        if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and isinstance(n.func.value,ast.Name):
            if n.func.value.id=='self' and n.func.attr.startswith('assert') and hasattr(unittest.TestCase,n.func.attr) and n.args:
                if n.func.attr=='assertRaises' or (n.func.attr not in ('assertEqual','assertIs') or len(n.args)<2 or ast.dump(n.args[0])!=ast.dump(n.args[1])) and any(not isinstance(x,ast.Constant) for x in n.args):
                    return True
    return False


def scoped_nodes(fn):
    pending=list(fn.body)
    while pending:
        node=pending.pop()
        if not isinstance(node,(*FUNCTION,ast.ClassDef,ast.Lambda)):
            yield node
            pending.extend(ast.iter_child_nodes(node))


