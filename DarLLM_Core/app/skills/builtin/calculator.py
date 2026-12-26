from __future__ import annotations

import ast
import operator


_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _evaluate(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _evaluate(node.body)

    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return node.value

    if isinstance(node, ast.BinOp):
        operation = _BIN_OPS.get(type(node.op))
        if operation is None:
            raise ValueError("Unsupported operator.")

        left = _evaluate(node.left)
        right = _evaluate(node.right)

        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("Exponent is too large.")

        result = operation(left, right)

        if isinstance(result, complex):
            raise ValueError("The result is not a real number.")

        if abs(result) > 1e100:
            raise ValueError("Result is too large.")

        return result

    if isinstance(node, ast.UnaryOp):
        operation = _UNARY_OPS.get(type(node.op))
        if operation is None:
            raise ValueError("Unsupported unary operator.")

        return operation(_evaluate(node.operand))

    raise ValueError("Only basic arithmetic is allowed.")


def run(context: dict, arguments: dict) -> str:
    expression = str(
        arguments.get("expression")
        or arguments.get("input")
        or ""
    ).strip()

    if not expression:
        raise ValueError("No expression was provided.")

    tree = ast.parse(expression, mode="eval")
    result = _evaluate(tree)

    if isinstance(result, float) and result.is_integer():
        result = int(result)

    return str(result)
