import math
import re
import time

import pytest

from shincad.core.params import ParameterError, ParameterTable

re_escape = re.escape


def accepted(**values) -> ParameterTable:
    table = ParameterTable()
    for name, value in values.items():
        table.set(name, value)
    return table


def test_arithmetic_and_parens_and_precedence():
    table = accepted()
    assert table.evaluate("1+2*3") == 7.0
    assert table.evaluate("(1+2)*3") == 9.0
    assert table.evaluate("10-4/2") == 8.0
    assert table.evaluate("2*3**2") == 18.0
    assert table.evaluate("-3+5") == 2.0
    assert table.evaluate("+7") == 7.0
    assert table.evaluate("7//2") == 3.0
    assert table.evaluate("7%3") == 1.0
    assert table.evaluate("2**3") == 8.0


def test_param_reference_and_chained_reference():
    table = accepted(a=5, b="a*2", c="b+sqrt(a)")
    result = table.evaluate_all()
    assert math.isclose(result["a"], 5.0)
    assert math.isclose(result["b"], 10.0)
    assert math.isclose(result["c"], 10.0 + math.sqrt(5.0))


def test_order_preserved_on_add_and_overwrite():
    table = accepted(width=10, height="width*2", depth=3)
    assert table.names() == ["width", "height", "depth"]
    table.set("width", 20)
    assert table.names() == ["width", "height", "depth"]
    assert table.raw("width") == 20


def test_trig_uses_degrees():
    table = accepted()
    assert math.isclose(table.evaluate("sin(30)"), 0.5)
    assert math.isclose(table.evaluate("cos(60)"), 0.5)
    assert math.isclose(table.evaluate("tan(45)"), 1.0)
    assert math.isclose(table.evaluate("asin(0.5)"), 30.0)
    assert math.isclose(table.evaluate("acos(0.5)"), 60.0)
    assert math.isclose(table.evaluate("atan(1)"), 45.0)
    assert math.isclose(table.evaluate("atan2(1,1)"), 45.0)
    assert math.isclose(table.evaluate("radians(180)"), math.pi)
    assert math.isclose(table.evaluate("degrees(pi)"), 180.0)


def test_utility_functions():
    table = accepted(a=3, b=7)
    assert table.evaluate("min(a,b)") == 3.0
    assert table.evaluate("max(a,b)") == 7.0
    assert math.isclose(table.evaluate("sqrt(16)"), 4.0)
    assert table.evaluate("abs(-5)") == 5.0
    assert table.evaluate("round(3.6)") == 4.0
    assert table.evaluate("floor(3.9)") == 3.0
    assert table.evaluate("ceil(3.1)") == 4.0
    assert table.evaluate("round(3.14159,2)") == 3.14


def test_constants_pi_and_e():
    table = accepted(circ="pi*2", e1="e")
    assert math.isclose(table.evaluate("pi"), math.pi)
    assert math.isclose(table.evaluate("e"), math.e)
    assert math.isclose(table.evaluate_all()["circ"], math.pi * 2)


def test_direct_circular_reference_message_has_path():
    table = accepted()
    table.set("a", "a*2")
    with pytest.raises(ParameterError, match=re_escape("circular reference: a -> a")):
        table.evaluate_all()


def test_indirect_circular_reference_message_has_path():
    table = accepted()
    table.set("a", "b*2")
    table.set("b", "a*2")
    with pytest.raises(ParameterError, match=re_escape("circular reference: a -> b -> a")):
        table.evaluate_all()


def test_self_circular_reference():
    table = accepted()
    table.set("a", "a+1")
    with pytest.raises(ParameterError, match=re_escape("circular reference: a -> a")):
        table.evaluate("a")


def test_three_node_circular_reference():
    table = accepted()
    table.set("a", "b+1")
    table.set("b", "c+1")
    table.set("c", "a+1")
    with pytest.raises(ParameterError, match=re_escape("a -> b -> c -> a")):
        table.evaluate("a+1")


def test_unknown_name_raises_with_name_in_message():
    table = accepted(width=5)
    with pytest.raises(ParameterError, match="total_length"):
        table.evaluate("width + total_length")
    table.set("a", "missing*2")
    with pytest.raises(ParameterError, match="missing"):
        table.evaluate_all()


def test_division_by_zero_raises():
    table = accepted(a=0)
    with pytest.raises(ParameterError, match="division by zero"):
        table.evaluate("1/a")
    with pytest.raises(ParameterError):
        table.evaluate("10/0")


@pytest.mark.parametrize("expr", ["10**500", "2**101", "2**-101"])
def test_exponent_magnitude_limit(expr):
    table = accepted()
    with pytest.raises(ParameterError, match="exponent"):
        table.evaluate(expr)


def test_exponent_ok_at_limit():
    table = accepted()
    assert table.evaluate("2**(-100)") == 2.0**-100.0
    assert math.isclose(table.evaluate("2**100"), 2.0**100)


@pytest.mark.parametrize(
    "expr",
    [
        "__import__('os')",
        "a.b",
        "a[0]",
        "1<2",
        "lambda: 1",
        "[x for x in y]",
        "open('f')",
        "'a'",
        '"a"',
        "True",
        "False",
        "None",
        "a if b else c",
        "{1:2}",
        "(1,2)",
        "f'{a}'",
        "a;b",
        "await a",
        "max(*a)",
    ],
)
def test_rejected_expressions(expr):
    table = accepted(a=1, b=2)
    with pytest.raises(ParameterError):
        table.evaluate(expr)


@pytest.mark.parametrize("expr", ["", "1+", "(1", "1 & 2", "@", "a = 5"])
def test_syntax_errors_rejected(expr):
    table = accepted()
    with pytest.raises(ParameterError):
        table.evaluate(expr)


def test_rejected_on_set_too():
    table = accepted()
    with pytest.raises(ParameterError):
        table.set("bad", "1<2")
    with pytest.raises(ParameterError):
        table.set("bad", "__import__('os')")


def test_bool_value_rejected_on_set_and_evaluate():
    table = accepted()
    with pytest.raises(ParameterError, match="bool"):
        table.set("flag", True)
    with pytest.raises(ParameterError):
        table.evaluate(True)


def test_invalid_names_rejected():
    table = accepted()
    for bad in ["1a", "a b", "a-b", "", "a.b", "π", "a\n", "a\nb"]:
        with pytest.raises(ParameterError):
            table.set(bad, 1)


def test_reserved_names_rejected():
    table = accepted()
    for bad in ["sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sqrt", "abs",
                "min", "max", "round", "floor", "ceil", "radians", "degrees", "pi", "e"]:
        with pytest.raises(ParameterError):
            table.set(bad, 1)


def test_non_string_non_number_value_rejected():
    table = accepted()
    with pytest.raises(ParameterError):
        table.set("bad", [1, 2])
    with pytest.raises(ParameterError):
        table.set("bad", None)


def test_nan_and_inf_rejected():
    table = accepted()
    with pytest.raises(ParameterError):
        table.set("a", float("nan"))
    with pytest.raises(ParameterError):
        table.set("a", float("inf"))
    with pytest.raises(ParameterError):
        table.evaluate("sqrt(-1)")


def test_delete_and_contains_and_len():
    table = accepted(a=1, b=2)
    assert len(table) == 2
    assert "a" in table
    assert "zz" not in table
    table.delete("a")
    assert "a" not in table
    with pytest.raises(ParameterError, match="unknown parameter"):
        table.delete("a")
    with pytest.raises(ParameterError, match="unknown parameter"):
        table.raw("a")


def test_evaluate_numeric_passthrough():
    table = accepted()
    assert table.evaluate(5) == 5.0
    assert table.evaluate(2.5) == 2.5
    assert table.evaluate(-3) == -3.0
    assert isinstance(table.evaluate(5), float)


def test_roundtrip_from_dict_to_dict():
    source = {"width": 10, "height": "width*2", "name_text": "box"}
    table = ParameterTable.from_dict(source)
    assert table.to_dict() == source
    again = ParameterTable.from_dict(table.to_dict())
    assert again.to_dict() == source
    assert again.names() == ["width", "height", "name_text"]


def test_from_dict_validates():
    with pytest.raises(ParameterError):
        ParameterTable.from_dict({"bad name": 1})
    with pytest.raises(ParameterError):
        ParameterTable.from_dict({"x": "1<2"})


def test_overlong_expression_rejected():
    table = accepted()
    long_expr = "1+" * 300 + "1"
    assert len(long_expr) > 500
    with pytest.raises(ParameterError, match="maximum length"):
        table.evaluate(long_expr)
    with pytest.raises(ParameterError, match="maximum length"):
        table.set("x", long_expr)


def test_expression_length_exactly_at_limit_ok():
    table = accepted()
    expr = "1+" * 249 + "1"
    assert len(expr) == 499
    assert table.evaluate(expr) == 250.0


def test_init_with_values_dict():
    table = ParameterTable({"a": 1, "b": "a*2"})
    assert table.names() == ["a", "b"]
    assert math.isclose(table.evaluate_all()["b"], 2.0)


def test_evaluate_all_error_propagates():
    table = accepted(ok=1, bad="missing+1")
    with pytest.raises(ParameterError):
        table.evaluate_all()


def test_huge_float_overflow_rejected():
    table = accepted()
    with pytest.raises(ParameterError, match="finite"):
        table.evaluate("1e308*10")


def test_empty_expr_string_rejected():
    table = accepted()
    with pytest.raises(ParameterError):
        table.evaluate("   ")


def test_nested_call_whitelisted_only():
    table = accepted(a=2)
    assert math.isclose(table.evaluate("sqrt(max(a,5)+min(1,0))"), math.sqrt(5.0))
    with pytest.raises(ParameterError):
        table.evaluate("__dict__")
    with pytest.raises(ParameterError):
        table.evaluate("type(1)")


# ------------------------------------------------------------------ fix round 1


def test_negative_base_non_integer_power_is_not_real():
    table = accepted()
    with pytest.raises(ParameterError, match="not a real number"):
        table.evaluate("(-8)**0.5")
    with pytest.raises(ParameterError, match="not a real number"):
        table.evaluate("(-8)**(1/3)")


def test_deep_reference_chain_hits_limit():
    values = {"p0": "p1+1"}
    for i in range(1, 400):
        values[f"p{i}"] = f"p{i+1}+1"
    values["p400"] = "1"
    table = ParameterTable(values)
    with pytest.raises(ParameterError, match="reference chain too deep"):
        table.evaluate("p0")
    with pytest.raises(ParameterError, match="reference chain too deep"):
        table.evaluate_all()


def test_chain_at_or_below_limit_ok():
    values = {"a0": "a1+1"}
    for i in range(1, 63):
        values[f"a{i}"] = f"a{i+1}+1"
    values["a63"] = "1"
    table = ParameterTable(values)
    assert table.evaluate("a0") == 64.0


@pytest.mark.parametrize("values", [[("a", 1)], "x", 5])
def test_init_rejects_non_dict(values):
    with pytest.raises(ParameterError):
        ParameterTable(values)


def test_init_accepts_none():
    assert len(ParameterTable(None)) == 0


@pytest.mark.parametrize("values", [None, [("a", 1)], "x"])
def test_from_dict_rejects_non_dict(values):
    with pytest.raises(ParameterError):
        ParameterTable.from_dict(values)


def test_set_rejects_non_string_name():
    table = accepted()
    for bad_name in [3, None, ("a",), 1.5, True]:
        with pytest.raises(ParameterError):
            table.set(bad_name, 1)


def test_set_rejects_huge_int_value():
    table = accepted()
    with pytest.raises(ParameterError):
        table.set("k", 10**400)


def test_evaluate_rejects_non_number_non_string():
    table = accepted()
    for bad in [None, [1], {"a": 1}, (1,), object()]:
        with pytest.raises(ParameterError):
            table.evaluate(bad)


def test_arity_errors():
    table = accepted()
    with pytest.raises(ParameterError, match=re_escape("sin() takes 1 argument, got 0")):
        table.evaluate("sin()")
    with pytest.raises(ParameterError, match=re_escape("atan2() takes 2 arguments, got 1")):
        table.evaluate("atan2(1)")
    with pytest.raises(ParameterError, match=re_escape("abs() takes 1 argument, got 2")):
        table.evaluate("abs(1,2)")
    with pytest.raises(ParameterError, match=re_escape("round() takes 1-2 arguments, got 3")):
        table.evaluate("round(1,2,3)")
    with pytest.raises(ParameterError, match=re_escape("min() takes at least 1 argument, got 0")):
        table.evaluate("min()")


def test_keyword_arguments_rejected():
    table = accepted()
    with pytest.raises(ParameterError, match="keyword"):
        table.evaluate("round(x=1)")
    with pytest.raises(ParameterError, match="keyword"):
        table.evaluate("round(1, ndigits=2)")


def test_star_args_rejected():
    table = accepted(a=1)
    with pytest.raises(ParameterError, match="starred"):
        table.evaluate("max(*a)")


def test_round_ndigits_must_be_integer_valued():
    table = accepted()
    with pytest.raises(ParameterError, match="integer"):
        table.evaluate("round(1.5, 1.5)")
    assert table.evaluate("round(1.55, 1)") == 1.6
    assert table.evaluate("round(1.55, 1.0)") == 1.6


def test_repeated_reference_chain_is_linear_time():
    values = {}
    for i in range(40):
        values[f"p{i}"] = f"p{i+1}+p{i+1}"
    values["p40"] = "1"
    table = ParameterTable(values)
    start = time.perf_counter()
    result = table.evaluate("p0")
    elapsed = time.perf_counter() - start
    assert result == float(2**40)
    assert elapsed < 1.0


def test_diamond_chain_evaluate_all_is_linear_time():
    values = {}
    for i in range(30):
        values[f"p{i}"] = f"p{i+1}+p{i+1}"
    values["p30"] = "1"
    table = ParameterTable(values)
    start = time.perf_counter()
    result = table.evaluate_all()
    elapsed = time.perf_counter() - start
    assert result["p0"] == float(2**30)
    assert elapsed < 1.0


def test_changed_parameter_not_served_from_stale_cache():
    table = accepted(a=1, b="a*2")
    assert table.evaluate("b") == 2.0
    table.set("a", 3)
    assert table.evaluate("b") == 6.0
