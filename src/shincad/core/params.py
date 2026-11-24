"""Parameter table with safe expression evaluation.

Values are numbers or expression strings. Expressions are parsed with
``ast`` and restricted to a whitelist of nodes and functions; ``eval``
and ``exec`` are never used. Every failure path raises ``ParameterError``.
"""

from __future__ import annotations

import ast
import math
import re
from collections.abc import Callable

__all__ = ["ParameterError", "ParameterTable"]


class ParameterError(ValueError):
    """Raised when a parameter definition or expression is invalid."""


_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_MAX_EXPR_LENGTH = 500
_MAX_EXPONENT = 100.0
_MAX_REFERENCE_DEPTH = 64

_ALLOWED_BIN_OPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow)
_ALLOWED_UNARY_OPS = (ast.UAdd, ast.USub)


def _degrees_func(inner: Callable[[float], float]) -> Callable[[float], float]:
    def wrapper(value: float) -> float:
        return math.degrees(inner(value))

    return wrapper


# Trigonometric functions take and return degrees (sin(30) == 0.5),
# matching the convention for user-facing angle input in CAD.
#
# Single source of truth for the function whitelist: (impl, min_args, max_args).
# max_args == -1 means variable argument count (no upper limit).
_FUNCTIONS: dict[str, tuple[Callable[..., float], int, int]] = {
    "sin": (lambda x: math.sin(math.radians(x)), 1, 1),
    "cos": (lambda x: math.cos(math.radians(x)), 1, 1),
    "tan": (lambda x: math.tan(math.radians(x)), 1, 1),
    "asin": (_degrees_func(math.asin), 1, 1),
    "acos": (_degrees_func(math.acos), 1, 1),
    "atan": (_degrees_func(math.atan), 1, 1),
    "atan2": (lambda y, x: math.degrees(math.atan2(y, x)), 2, 2),
    "sqrt": (math.sqrt, 1, 1),
    "abs": (abs, 1, 1),
    "min": (min, 1, -1),
    "max": (max, 1, -1),
    "round": (round, 1, 2),
    "floor": (lambda x: float(math.floor(x)), 1, 1),
    "ceil": (lambda x: float(math.ceil(x)), 1, 1),
    "radians": (math.radians, 1, 1),
    "degrees": (math.degrees, 1, 1),
}

_RESERVED_NAMES = frozenset(_FUNCTIONS) | {"pi", "e"}

_FUNCTION_NAMES: dict[str, Callable[..., float]] = {k: impl for k, (impl, _, _) in _FUNCTIONS.items()}


def _arity_message(name: str, argc: int, min_args: int, max_args: int) -> str:
    if min_args == max_args:
        expected = f"{min_args} argument" if min_args == 1 else f"{min_args} arguments"
    elif max_args == -1:
        expected = f"at least {min_args} argument" if min_args == 1 else f"at least {min_args} arguments"
    else:
        expected = f"{min_args}-{max_args} arguments"
    return f"{name}() takes {expected}, got {argc}"


def _to_finite_float(value: object, context: str) -> float:
    if isinstance(value, complex):
        raise ParameterError(f"{context} is not a real number")
    try:
        result = float(value)  # type: ignore[arg-type]
    except OverflowError:
        raise ParameterError(f"{context} is too large to represent as a finite float") from None
    except (TypeError, ValueError) as exc:
        raise ParameterError(f"{context} is not a real number: {exc}") from None
    if not math.isfinite(result):
        raise ParameterError(f"{context} is not a finite number")
    return result


class ParameterTable:
    """Ordered table of named parameters; values are numbers or expressions."""

    def __init__(self, values: dict[str, float | int | str] | None = None) -> None:
        self._raws: dict[str, float | int | str] = {}
        if values is None:
            return
        if not isinstance(values, dict):
            raise ParameterError(
                f"values must be a dict or None, got {type(values).__name__}"
            )
        for name, value in values.items():
            self.set(name, value)

    def set(self, name: str, value: float | int | str) -> None:
        """Add or overwrite a parameter, keeping the original order on overwrite."""
        if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
            raise ParameterError(f"invalid parameter name: {name!r}")
        if name in _RESERVED_NAMES:
            raise ParameterError(f"parameter name is reserved: {name!r}")
        if isinstance(value, bool):
            raise ParameterError(
                f"value for parameter {name!r} must be a number or expression string, got bool"
            )
        if isinstance(value, (int, float)):
            _to_finite_float(value, f"parameter {name!r}")
        elif isinstance(value, str):
            self._parse_expression(value, f"parameter {name!r}")
        else:
            raise ParameterError(
                f"value for parameter {name!r} must be a number or expression string, "
                f"got {type(value).__name__}"
            )
        self._raws[name] = value

    def delete(self, name: str) -> None:
        if not isinstance(name, str) or name not in self._raws:
            raise ParameterError(f"unknown parameter: {name!r}")
        del self._raws[name]

    def names(self) -> list[str]:
        return list(self._raws)

    def raw(self, name: str) -> float | int | str:
        if not isinstance(name, str) or name not in self._raws:
            raise ParameterError(f"unknown parameter: {name!r}")
        return self._raws[name]

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self._raws

    def __len__(self) -> int:
        return len(self._raws)

    def evaluate(self, expr: float | int | str) -> float:
        """Evaluate a number or expression string into a finite float."""
        try:
            return self._evaluate(expr)
        except RecursionError:
            raise ParameterError(
                "reference chain too deep: recursion limit exceeded during evaluation"
            ) from None

    def evaluate_all(self) -> dict[str, float]:
        try:
            cache: dict[str, float] = {}
            return {name: self._resolve(name, (), cache) for name in self._raws}
        except RecursionError:
            raise ParameterError(
                "reference chain too deep: recursion limit exceeded during evaluation"
            ) from None

    def _evaluate(self, expr: float | int | str) -> float:
        if isinstance(expr, bool):
            raise ParameterError("boolean values are not allowed")
        if isinstance(expr, (int, float)):
            return _to_finite_float(expr, "value")
        if isinstance(expr, str):
            tree = self._parse_expression(expr, "expression")
            cache: dict[str, float] = {}
            return self._eval_node(tree.body, (), cache)
        raise ParameterError(
            f"expression must be a number or expression string, got {type(expr).__name__}"
        )

    def to_dict(self) -> dict[str, float | int | str]:
        return dict(self._raws)

    @classmethod
    def from_dict(cls, values: dict[str, float | int | str]) -> "ParameterTable":
        if not isinstance(values, dict):
            raise ParameterError(f"values must be a dict, got {type(values).__name__}")
        table = cls()
        for name, value in values.items():
            table.set(name, value)
        return table

    def _parse_expression(self, expr: str, context: str) -> ast.Expression:
        if len(expr) > _MAX_EXPR_LENGTH:
            raise ParameterError(
                f"{context} exceeds the maximum length of {_MAX_EXPR_LENGTH} characters"
            )
        try:
            tree = ast.parse(expr, mode="eval")
        except (SyntaxError, ValueError) as exc:
            raise ParameterError(f"syntax error in {context}: {exc}") from None
        self._check_node(tree.body)
        return tree

    def _check_node(self, node: ast.AST) -> None:
        if isinstance(node, ast.Constant):
            value = node.value
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ParameterError(f"constant {value!r} is not allowed in expressions")
            if isinstance(value, float) and not math.isfinite(value):
                raise ParameterError("non-finite constants are not allowed in expressions")
        elif isinstance(node, ast.Name):
            pass
        elif isinstance(node, ast.BinOp):
            if not isinstance(node.op, _ALLOWED_BIN_OPS):
                raise ParameterError(
                    f"operator {type(node.op).__name__} is not allowed in expressions"
                )
            self._check_node(node.left)
            self._check_node(node.right)
        elif isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, _ALLOWED_UNARY_OPS):
                raise ParameterError(
                    f"operator {type(node.op).__name__} is not allowed in expressions"
                )
            self._check_node(node.operand)
        elif isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise ParameterError("only calls to whitelisted functions are allowed")
            func_name = node.func.id
            if func_name not in _FUNCTIONS:
                raise ParameterError(
                    f"function {func_name!r} is not allowed in expressions"
                )
            if node.keywords:
                raise ParameterError("keyword arguments are not allowed in expressions")
            if getattr(node, "starred_args", False):
                raise ParameterError("starred arguments are not allowed in expressions")
            min_args, max_args = _FUNCTIONS[func_name][1], _FUNCTIONS[func_name][2]
            argc = len(node.args)
            if argc < min_args or (max_args != -1 and argc > max_args):
                raise ParameterError(_arity_message(func_name, argc, min_args, max_args))
            for arg in node.args:
                if isinstance(arg, ast.Starred):
                    raise ParameterError("starred arguments are not allowed in expressions")
                self._check_node(arg)
        else:
            raise ParameterError(
                f"syntax element {type(node).__name__} is not allowed in expressions"
            )

    def _eval_node(self, node: ast.AST, chain: tuple[str, ...], cache: dict[str, float]) -> float:
        if isinstance(node, ast.Constant):
            return _to_finite_float(node.value, "constant")
        if isinstance(node, ast.Name):
            return self._resolve(node.id, chain, cache)
        if isinstance(node, ast.UnaryOp):
            operand = self._eval_node(node.operand, chain, cache)
            return -operand if isinstance(node.op, ast.USub) else operand
        if isinstance(node, ast.BinOp):
            return self._eval_binop(node, chain, cache)
        if isinstance(node, ast.Call):
            return self._eval_call(node, chain, cache)
        raise ParameterError(
            f"syntax element {type(node).__name__} is not allowed in expressions"
        )

    def _resolve(self, name: str, chain: tuple[str, ...], cache: dict[str, float]) -> float:
        if name in cache:
            return cache[name]
        if name in chain:
            path = " -> ".join(chain + (name,))
            raise ParameterError(f"circular reference: {path}")
        if len(chain) >= _MAX_REFERENCE_DEPTH:
            raise ParameterError(
                f"reference chain too deep: depth {len(chain) + 1} exceeds the limit of {_MAX_REFERENCE_DEPTH}"
            )
        if name == "pi":
            return math.pi
        if name == "e":
            return math.e
        if name not in self._raws:
            raise ParameterError(f"unknown parameter: {name!r}")
        raw = self._raws[name]
        if isinstance(raw, str):
            tree = self._parse_expression(raw, f"parameter {name!r}")
            result = self._eval_node(tree.body, chain + (name,), cache)
        else:
            result = _to_finite_float(raw, f"parameter {name!r}")
        cache[name] = result
        return result

    def _eval_binop(
        self, node: ast.BinOp, chain: tuple[str, ...], cache: dict[str, float]
    ) -> float:
        left = self._eval_node(node.left, chain, cache)
        right = self._eval_node(node.right, chain, cache)
        if isinstance(node.op, ast.Pow) and abs(right) > _MAX_EXPONENT:
            raise ParameterError(
                f"exponent magnitude {abs(right)} exceeds the limit of {_MAX_EXPONENT}"
            )
        try:
            if isinstance(node.op, ast.Add):
                result = left + right
            elif isinstance(node.op, ast.Sub):
                result = left - right
            elif isinstance(node.op, ast.Mult):
                result = left * right
            elif isinstance(node.op, ast.Div):
                result = left / right
            elif isinstance(node.op, ast.FloorDiv):
                result = left // right
            elif isinstance(node.op, ast.Mod):
                result = left % right
            else:
                result = left**right
        except ZeroDivisionError:
            raise ParameterError("division by zero") from None
        except OverflowError:
            raise ParameterError("result exceeds the finite float range") from None
        except ValueError as exc:
            raise ParameterError(f"invalid arithmetic operation: {exc}") from None
        return _to_finite_float(result, "result")

    def _eval_call(
        self, node: ast.Call, chain: tuple[str, ...], cache: dict[str, float]
    ) -> float:
        assert isinstance(node.func, ast.Name)
        name = node.func.id
        func, min_args, max_args = _FUNCTIONS[name]
        args = [self._eval_node(arg, chain, cache) for arg in node.args]
        argc = len(args)
        if argc < min_args or (max_args != -1 and argc > max_args):
            raise ParameterError(_arity_message(name, argc, min_args, max_args))
        try:
            if name == "round":
                if len(args) == 2:
                    ndigits = args[1]
                    if not float(ndigits).is_integer():
                        raise ParameterError(
                            f"round() second argument must be an integer-valued number, got {ndigits}"
                        )
                    result = float(round(args[0], int(ndigits)))
                else:
                    result = float(round(args[0]))
            else:
                result = func(*args)
        except ParameterError:
            raise
        except TypeError as exc:
            raise ParameterError(f"invalid arguments for {name!r}: {exc}") from None
        except ZeroDivisionError:
            raise ParameterError(f"division by zero in {name!r}") from None
        except (ValueError, OverflowError) as exc:
            raise ParameterError(f"math error in {name!r}: {exc}") from None
        return _to_finite_float(result, f"result of {name!r}")
