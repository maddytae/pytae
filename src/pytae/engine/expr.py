"""Polars AST expression compiler and mutate() execution engine."""

from __future__ import annotations

import ast
import re
from collections.abc import Sequence
from typing import Any

import polars as pl

from pytae._parsing import (
    _replace_underscore_placeholder,
    _resolve_multi_target_cols,
    _rewrite_col_refs,
)
from pytae.engine.core import _df_columns, _df_schema


def _is_float_or_numeric_expr(node: ast.AST, schema: Any | None) -> bool:
    if schema is None:
        return True
    if isinstance(node, ast.Name):
        col_type = schema.get(node.id)
        if col_type is not None:
            return getattr(col_type, "is_float", lambda: False)() or getattr(col_type, "is_numeric", lambda: False)()
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Div):
            return True
        return _is_float_or_numeric_expr(node.left, schema) or _is_float_or_numeric_expr(node.right, schema)
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name) and node.func.id in ("sqrt", "log", "exp", "mean", "std", "var"):
            return True
    return True


_DTYPE_MAP: dict[str, pl.DataType] = {
    "int": pl.Int64(),
    "int64": pl.Int64(),
    "i64": pl.Int64(),
    "integer": pl.Int64(),
    "bigint": pl.Int64(),
    "int32": pl.Int32(),
    "i32": pl.Int32(),
    "int16": pl.Int16(),
    "i16": pl.Int16(),
    "smallint": pl.Int16(),
    "int8": pl.Int8(),
    "i8": pl.Int8(),
    "tinyint": pl.Int8(),
    "uint64": pl.UInt64(),
    "u64": pl.UInt64(),
    "uint32": pl.UInt32(),
    "u32": pl.UInt32(),
    "uint16": pl.UInt16(),
    "u16": pl.UInt16(),
    "uint8": pl.UInt8(),
    "u8": pl.UInt8(),
    "float": pl.Float64(),
    "float64": pl.Float64(),
    "f64": pl.Float64(),
    "double": pl.Float64(),
    "float32": pl.Float32(),
    "f32": pl.Float32(),
    "str": pl.String(),
    "string": pl.String(),
    "varchar": pl.String(),
    "text": pl.String(),
    "bool": pl.Boolean(),
    "boolean": pl.Boolean(),
    "date": pl.Date(),
    "datetime": pl.Datetime(),
    "timestamp": pl.Datetime(),
}


ROLLING_METHODS: dict[str, str] = {
    "rolling_mean": "rolling_mean",
    "roll_mean": "rolling_mean",
    "rolling_sum": "rolling_sum",
    "roll_sum": "rolling_sum",
    "rolling_std": "rolling_std",
    "roll_std": "rolling_std",
    "rolling_var": "rolling_var",
    "roll_var": "rolling_var",
    "rolling_min": "rolling_min",
    "roll_min": "rolling_min",
    "rolling_max": "rolling_max",
    "roll_max": "rolling_max",
    "rolling_median": "rolling_median",
    "roll_median": "rolling_median",
}


def _parse_rolling_params(args_nodes: Sequence[ast.AST], keywords: list[ast.keyword]) -> tuple[int, int | None, bool]:
    window: int | None = None
    min_periods: int | None = None
    center: bool = False

    for kw in keywords:
        if kw.arg in ("window", "window_size", "n"):
            if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, (int, float)):
                window = int(kw.value.value)
        elif kw.arg == "min_periods":
            if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, (int, float)):
                min_periods = int(kw.value.value)
        elif kw.arg == "center":
            if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, bool):
                center = kw.value.value

    if window is None and len(args_nodes) >= 1:
        a0 = args_nodes[0]
        if isinstance(a0, ast.Constant) and isinstance(a0.value, (int, float)):
            window = int(a0.value)
    if min_periods is None and len(args_nodes) >= 2:
        a1 = args_nodes[1]
        if isinstance(a1, ast.Constant) and isinstance(a1.value, bool):
            center = a1.value
        elif isinstance(a1, ast.Constant) and isinstance(a1.value, (int, float)):
            min_periods = int(a1.value)
    if not center and len(args_nodes) >= 3:
        a2 = args_nodes[2]
        if isinstance(a2, ast.Constant) and isinstance(a2.value, bool):
            center = a2.value

    if window is None or window <= 0:
        raise ValueError("Rolling function requires a positive integer window size (e.g. rolling_mean(col, 7) or window=7).")

    return window, min_periods, center


def _call_polars_rolling(expr: pl.Expr, method_name: str, window: int, min_p: int | None, center: bool) -> pl.Expr:
    fn = getattr(expr, method_name)
    kwargs: dict[str, Any] = {"window_size": window}
    if center:
        kwargs["center"] = center
    if min_p is not None:
        try:
            return fn(**kwargs, min_samples=min_p)
        except TypeError:
            return fn(**kwargs, min_periods=min_p)
    return fn(**kwargs)


def _ast_to_polars_expr(
    node: ast.AST,
    col_names: set[str],
    col_map: dict[str, str],
    by: list[str] | None = None,
    schema: Any | None = None,
    params: dict[str, Any] | None = None,
) -> pl.Expr:
    """Recursively convert a Python AST expression node to a Polars Expression."""
    if isinstance(node, ast.Expression):
        return _ast_to_polars_expr(node.body, col_names, col_map, by, schema, params)
    if isinstance(node, ast.Constant):
        return pl.lit(node.value)
    if isinstance(node, ast.Name):
        if node.id in col_map:
            return pl.col(col_map[node.id])
        if node.id in col_names:
            return pl.col(node.id)
        import difflib

        close = difflib.get_close_matches(str(node.id), [str(c) for c in col_names], n=1)
        hint = f" (did you mean '{close[0]}'?)" if close else ""
        if node.id == "n":
            hint += ". If you intended to count rows, use canonical 'count()'"
        raise KeyError(
            f"column '{node.id}' not found in DataFrame{hint}. "
            f"if you intended a string literal, quote it like '{node.id}'"
        )
    if isinstance(node, ast.BinOp):
        left = _ast_to_polars_expr(node.left, col_names, col_map, by, schema, params)
        right = _ast_to_polars_expr(node.right, col_names, col_map, by, schema, params)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.FloorDiv):
            return left // right
        if isinstance(node.op, ast.Mod):
            return left % right
        if isinstance(node.op, ast.Pow):
            is_neg_lit = (
                isinstance(node.right, ast.Constant)
                and isinstance(node.right.value, (int, float))
                and node.right.value < 0
            ) or (isinstance(node.right, ast.UnaryOp) and isinstance(node.right.op, ast.USub))
            is_int_base_col_exp = isinstance(node.left, ast.Constant) and isinstance(node.left.value, int)
            if is_neg_lit or is_int_base_col_exp:
                return left.cast(pl.Float64) ** right
            return left**right
        if isinstance(node.op, ast.BitOr):
            return left | right
        if isinstance(node.op, ast.BitAnd):
            return left & right
        if isinstance(node.op, ast.BitXor):
            return left ^ right
        raise ValueError(f"Unsupported binary operator: {type(node.op)}")
    if isinstance(node, ast.UnaryOp):
        oprnd = _ast_to_polars_expr(node.operand, col_names, col_map, by, schema, params)
        if isinstance(node.op, ast.USub):
            return -oprnd
        if isinstance(node.op, ast.UAdd):
            return oprnd
        if isinstance(node.op, (ast.Not, ast.Invert)):
            return ~oprnd
        raise ValueError(f"Unsupported unary operator: {type(node.op)}")
    if isinstance(node, ast.Compare):
        curr_left = _ast_to_polars_expr(node.left, col_names, col_map, by, schema, params)
        cond_exprs = []
        for op, comp in zip(node.ops, node.comparators):
            right = _ast_to_polars_expr(comp, col_names, col_map, by, schema, params)
            if isinstance(op, ast.Eq):
                cond_exprs.append(curr_left == right)
            elif isinstance(op, ast.NotEq):
                cond_exprs.append(curr_left != right)
            elif isinstance(op, ast.Lt):
                cond_exprs.append(curr_left < right)
            elif isinstance(op, ast.LtE):
                cond_exprs.append(curr_left <= right)
            elif isinstance(op, ast.Gt):
                cond_exprs.append(curr_left > right)
            elif isinstance(op, ast.GtE):
                cond_exprs.append(curr_left >= right)
            else:
                raise ValueError(f"Unsupported comparison operator: {type(op)}")
            curr_left = right
        result = cond_exprs[0]
        for c_exp in cond_exprs[1:]:
            result = result & c_exp
        return result
    if isinstance(node, ast.BoolOp):
        vals = [_ast_to_polars_expr(v, col_names, col_map, by, schema, params) for v in node.values]
        res = vals[0]
        for v in vals[1:]:
            if isinstance(node.op, ast.And):
                res = res & v
            elif isinstance(node.op, ast.Or):
                res = res | v
            else:
                raise ValueError(f"Unsupported bool op: {type(node.op)}")
        return res
    if isinstance(node, ast.IfExp):
        test = _ast_to_polars_expr(node.test, col_names, col_map, by, schema, params)
        body = _ast_to_polars_expr(node.body, col_names, col_map, by, schema, params)
        orelse = _ast_to_polars_expr(node.orelse, col_names, col_map, by, schema, params)
        return pl.when(test).then(body).otherwise(orelse)
    if isinstance(node, ast.Attribute):
        if isinstance(node.value, ast.Attribute) and node.value.attr == "dt":
            obj_expr = _ast_to_polars_expr(node.value.value, col_names, col_map, by, schema, params)
            dt_prop = node.attr
            dt_map = {
                "year": lambda e: e.dt.year(),
                "quarter": lambda e: e.dt.quarter(),
                "month": lambda e: e.dt.month(),
                "day": lambda e: e.dt.day(),
                "weekday": lambda e: e.dt.weekday(),
                "ordinal_day": lambda e: e.dt.ordinal_day(),
                "dayofyear": lambda e: e.dt.ordinal_day(),
                "hour": lambda e: e.dt.hour(),
                "minute": lambda e: e.dt.minute(),
                "second": lambda e: e.dt.second(),
                "date": lambda e: e.dt.date(),
            }
            if dt_prop in dt_map:
                return dt_map[dt_prop](obj_expr)
            raise ValueError(f"Unsupported .dt attribute: '{dt_prop}'")
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Attribute) and node.func.attr == "map":
            raise ValueError(
                "In mutate, '.map()' method syntax is not supported. "
                "Use functional map(column, mapping, [default]) instead, e.g. map(species, {'Adelie': 'AD'})"
            )
        func_name = ""
        if isinstance(node.func, ast.Name):
            func_name = node.func.id
        elif isinstance(node.func, ast.Attribute):
            func_name = node.func.attr

        # 1. Attribute method calls (e.g. name.str.upper(), order_date.dt.strftime('%Y-%m'), val.cumsum(), val.fillna(0))
        if isinstance(node.func, ast.Attribute):
            attr_name = node.func.attr
            if isinstance(node.func.value, ast.Attribute) and node.func.value.attr == "dt":
                obj_expr = _ast_to_polars_expr(node.func.value.value, col_names, col_map, by, schema, params)
                dt_map = {
                    "year": lambda e: e.dt.year(),
                    "quarter": lambda e: e.dt.quarter(),
                    "month": lambda e: e.dt.month(),
                    "day": lambda e: e.dt.day(),
                    "weekday": lambda e: e.dt.weekday(),
                    "ordinal_day": lambda e: e.dt.ordinal_day(),
                    "dayofyear": lambda e: e.dt.ordinal_day(),
                    "hour": lambda e: e.dt.hour(),
                    "minute": lambda e: e.dt.minute(),
                    "second": lambda e: e.dt.second(),
                    "date": lambda e: e.dt.date(),
                }
                if attr_name in dt_map:
                    return dt_map[attr_name](obj_expr)
                if (
                    attr_name in ("strftime", "to_string")
                    and len(node.args) >= 1
                    and isinstance(node.args[0], ast.Constant)
                ):
                    return obj_expr.dt.strftime(str(node.args[0].value))
                if attr_name == "truncate" and len(node.args) >= 1 and isinstance(node.args[0], ast.Constant):
                    return obj_expr.dt.truncate(str(node.args[0].value))
                raise ValueError(f"Unsupported .dt method: '{attr_name}'")
            elif isinstance(node.func.value, ast.Attribute) and node.func.value.attr == "str":
                obj_expr = _ast_to_polars_expr(node.func.value.value, col_names, col_map, by, schema, params)
                if attr_name in ("upper", "to_uppercase"):
                    return obj_expr.str.to_uppercase()
                elif attr_name in ("lower", "to_lowercase"):
                    return obj_expr.str.to_lowercase()
                elif attr_name in ("title", "to_titlecase"):
                    return obj_expr.str.to_titlecase()
                elif attr_name in ("strip", "strip_chars"):
                    if node.args and isinstance(node.args[0], ast.Constant):
                        return obj_expr.str.strip_chars(str(node.args[0].value))
                    return obj_expr.str.strip_chars()
                elif attr_name in ("len", "len_chars"):
                    return obj_expr.str.len_chars()
                elif attr_name in ("replace", "replace_all") and len(node.args) >= 2:
                    literal = True
                    for kw in node.keywords:
                        if kw.arg == "literal" and isinstance(kw.value, ast.Constant):
                            literal = bool(kw.value.value)
                        elif kw.arg == "regex" and isinstance(kw.value, ast.Constant):
                            literal = not bool(kw.value.value)
                    pat = (
                        str(node.args[0].value)
                        if isinstance(node.args[0], ast.Constant)
                        else _ast_to_polars_expr(node.args[0], col_names, col_map, by, schema, params)
                    )
                    repl = (
                        str(node.args[1].value)
                        if isinstance(node.args[1], ast.Constant)
                        else _ast_to_polars_expr(node.args[1], col_names, col_map, by, schema, params)
                    )
                    return obj_expr.str.replace_all(pat, repl, literal=literal)
                elif attr_name == "slice" and len(node.args) >= 1:
                    offset = (
                        int(node.args[0].value)
                        if isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, (int, float, str))
                        else _ast_to_polars_expr(node.args[0], col_names, col_map, by, schema, params)
                    )
                    if len(node.args) >= 2:
                        length = (
                            int(node.args[1].value)
                            if isinstance(node.args[1], ast.Constant)
                            and isinstance(node.args[1].value, (int, float, str))
                            else _ast_to_polars_expr(node.args[1], col_names, col_map, by, schema, params)
                        )
                        return obj_expr.str.slice(offset, length)
                    return obj_expr.str.slice(offset)
                elif attr_name == "extract" and len(node.args) >= 1:
                    pat = str(node.args[0].value) if isinstance(node.args[0], ast.Constant) else ""
                    grp = (
                        int(node.args[1].value)
                        if len(node.args) >= 2
                        and isinstance(node.args[1], ast.Constant)
                        and isinstance(node.args[1].value, (int, float, str))
                        else 1
                    )
                    return obj_expr.str.extract(pat, group_index=grp)
                elif (
                    attr_name == "zfill"
                    and len(node.args) >= 1
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, (int, float, str))
                ):
                    return obj_expr.str.zfill(int(node.args[0].value))
                elif attr_name == "contains" and len(node.args) >= 1:
                    literal = False
                    for kw in node.keywords:
                        if kw.arg == "literal" and isinstance(kw.value, ast.Constant):
                            literal = bool(kw.value.value)
                    if isinstance(node.args[0], ast.Constant):
                        pat_val = str(node.args[0].value)
                        return obj_expr.str.contains(pat_val, literal=literal)
                    pat_expr = _ast_to_polars_expr(node.args[0], col_names, col_map, by, schema, params)
                    return obj_expr.str.contains(pat_expr, literal=literal)
                elif attr_name in ("startswith", "endswith"):
                    canonical = "starts_with" if attr_name == "startswith" else "ends_with"
                    raise ValueError(
                        f"'{attr_name}()' is retired in favor of canonical '{canonical}()'. "
                        f"Use .{canonical}(...) instead."
                    )
                elif attr_name == "starts_with" and len(node.args) >= 1:
                    if isinstance(node.args[0], ast.Constant):
                        return obj_expr.str.starts_with(str(node.args[0].value))
                    pat_expr = _ast_to_polars_expr(node.args[0], col_names, col_map, by, schema, params)
                    return obj_expr.str.starts_with(pat_expr)
                elif attr_name == "ends_with" and len(node.args) >= 1:
                    if isinstance(node.args[0], ast.Constant):
                        return obj_expr.str.ends_with(str(node.args[0].value))
                    pat_expr = _ast_to_polars_expr(node.args[0], col_names, col_map, by, schema, params)
                    return obj_expr.str.ends_with(pat_expr)
            elif isinstance(node.func.value, (ast.Name, ast.Call, ast.BinOp, ast.Attribute)) and (
                attr_name in (
                    "is_null",
                    "is_not_null",
                    "is_nan",
                    "is_not_nan",
                    "cumsum",
                    "cumprod",
                    "cummin",
                    "cummax",
                    "fillna",
                    "first",
                    "last",
                )
                or attr_name in ROLLING_METHODS
            ):
                obj_expr = _ast_to_polars_expr(node.func.value, col_names, col_map, by, schema, params)
                if attr_name in ROLLING_METHODS:
                    window, min_p, center = _parse_rolling_params(node.args, node.keywords)
                    pl_m = ROLLING_METHODS[attr_name]
                    expr = _call_polars_rolling(obj_expr, pl_m, window, min_p, center)
                    return expr.over(by) if by else expr
                if attr_name == "is_null":
                    expr = obj_expr.is_null()
                    return expr.over(by) if by else expr
                elif attr_name == "is_not_null":
                    expr = obj_expr.is_not_null()
                    return expr.over(by) if by else expr
                elif attr_name in ("is_nan", "is_not_nan"):
                    canonical = "is_not_null" if "not" in attr_name else "is_null"
                    raise ValueError(
                        f"filter(): '.{attr_name}()' is retired in favor of canonical '.{canonical}()'. "
                        "Pytae normalizes all missing and non-finite values to null uniformly."
                    )
                elif attr_name == "cumsum":
                    expr = obj_expr.cum_sum()
                    return expr.over(by) if by else expr
                elif attr_name == "cumprod":
                    expr = obj_expr.cum_prod()
                    return expr.over(by) if by else expr
                elif attr_name == "cummin":
                    expr = obj_expr.cum_min()
                    return expr.over(by) if by else expr
                elif attr_name == "cummax":
                    expr = obj_expr.cum_max()
                    return expr.over(by) if by else expr
                elif attr_name == "first":
                    expr = obj_expr.first()
                    return expr.over(by) if by else expr
                elif attr_name == "last":
                    expr = obj_expr.last()
                    return expr.over(by) if by else expr
                elif attr_name == "fillna":
                    val_expr = (
                        _ast_to_polars_expr(node.args[0], col_names, col_map, by, schema, params)
                        if node.args
                        else pl.lit(0)
                    )
                    for kw in node.keywords:
                        if kw.arg in ("nans", "fill_nans", "drop_nans"):
                            raise ValueError(
                                "fillna(): 'nans' is retired. Pytae normalizes all missing and non-finite values to null uniformly."
                            )
                    if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                        raise ValueError(
                            "fillna(): 'nans' is retired. Pytae normalizes all missing and non-finite values to null uniformly."
                        )
                    is_float = _is_float_or_numeric_expr(node.func.value, schema)
                    if is_float:
                        expr = obj_expr.fill_nan(val_expr).fill_null(val_expr)
                    else:
                        expr = obj_expr.fill_null(val_expr)
                    return expr.over(by) if by else expr

        # col(...) dynamic column resolution
        if func_name == "col" and len(node.args) >= 1:
            first_arg = node.args[0]
            if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                cname = str(first_arg.value)
            elif isinstance(first_arg, ast.Name):
                cname = col_map.get(first_arg.id, first_arg.id)
            else:
                try:
                    eval_res = ast.literal_eval(first_arg)
                    cname = str(eval_res)
                except Exception:
                    cname = ""
            cname = col_map.get(cname, cname)
            if schema is not None and cname not in schema:
                import difflib

                avail = list(schema.names()) if schema is not None else []
                close = difflib.get_close_matches(cname, avail, n=1)
                hint = f" (did you mean '{close[0]}'?)" if close else ""
                raise KeyError(f"column '{cname}' not found in DataFrame{hint}")
            return pl.col(cname)

        # 2. Functional map(...)
        if func_name == "map" and len(node.args) >= 2:
            col_expr = _ast_to_polars_expr(node.args[0], col_names, col_map, by, schema, params)
            mapping_node = node.args[1]
            if isinstance(mapping_node, ast.Dict):
                mapping: dict[Any, Any] = {}
                for k_node, v_node in zip(mapping_node.keys, mapping_node.values):
                    if k_node is not None and isinstance(k_node, ast.Constant) and isinstance(v_node, ast.Constant):
                        mapping[k_node.value] = v_node.value
                    elif k_node is not None:
                        mapping[ast.literal_eval(k_node)] = ast.literal_eval(v_node)
            else:
                mapping = ast.literal_eval(mapping_node)

            default_node = None
            if len(node.args) > 2:
                default_node = node.args[2]
            else:
                for kw in node.keywords:
                    if kw.arg == "default":
                        default_node = kw.value
                        break

            # Analyze value types in mapping
            val_types = {type(v) for v in mapping.values()}
            has_bool_val = bool in val_types
            has_non_bool_val = any(t is not bool for t in val_types)

            def_val = None
            def_is_constant = False
            if default_node is not None and isinstance(default_node, ast.Constant):
                def_val = default_node.value
                def_is_constant = True

            # If mapping dictionary is empty and default is boolean, treat as boolean mapping
            if not mapping and def_is_constant and isinstance(def_val, bool):
                has_bool_val = True

            if has_bool_val and has_non_bool_val:
                raise TypeError(
                    "map() cannot mix boolean and non-boolean values in mapping dictionary. "
                    "Polars requires homogeneous column dtypes; mixing them coerces booleans "
                    "to strings ('true'/'false'), which are both truthy in Python."
                )

            if has_bool_val:
                if def_is_constant and def_val is not None and not isinstance(def_val, bool):
                    raise TypeError(
                        f"map() cannot mix boolean mapping values with non-boolean default {def_val!r}. "
                        "Polars requires homogeneous column dtypes; coercing booleans to strings "
                        "would evaluate 'false' as truthy in Python."
                    )
            elif def_is_constant and isinstance(def_val, bool):
                raise TypeError(
                    f"map() cannot mix non-boolean mapping values with boolean default {def_val!r}. "
                    "Polars requires homogeneous column dtypes; coercing booleans to strings "
                    "would evaluate 'false' as truthy in Python."
                )

            if has_bool_val:
                if default_node is not None:
                    default_expr = _ast_to_polars_expr(default_node, col_names, col_map, by, schema, params)
                    expr = col_expr.replace_strict(mapping, default=default_expr, return_dtype=pl.Boolean)
                else:
                    expr = col_expr.replace_strict(mapping, default=None, return_dtype=pl.Boolean)
            elif default_node is not None:
                default_expr = _ast_to_polars_expr(default_node, col_names, col_map, by, schema, params)
                if hasattr(pl.Expr, "replace_strict"):
                    expr = col_expr.replace_strict(mapping, default=default_expr)
                else:
                    expr = col_expr.replace(mapping, default=default_expr)  # type: ignore[call-arg]
            else:
                # 2-argument map(col, mapping) preserves unmapped values by default
                expr = col_expr.replace(mapping)
            return expr.over(by) if by else expr

        # 3. case_when
        if func_name == "case_when":
            if not node.args and not node.keywords:
                raise ValueError("case_when expects at least one (condition, value) pair")
            default_expr = pl.lit(None)
            for kw in node.keywords:
                if kw.arg == "default":
                    default_expr = _ast_to_polars_expr(kw.value, col_names, col_map, by, schema, params)
            pairs: list[tuple[pl.Expr, pl.Expr]] = []
            has_tuple = any(isinstance(a, ast.Tuple) for a in node.args)
            if has_tuple:
                for i, a in enumerate(node.args):
                    if isinstance(a, ast.Tuple) and len(a.elts) == 2:
                        c = _ast_to_polars_expr(a.elts[0], col_names, col_map, by, schema, params)
                        v = _ast_to_polars_expr(a.elts[1], col_names, col_map, by, schema, params)
                        pairs.append((c, v))
                    elif i == len(node.args) - 1:
                        default_expr = _ast_to_polars_expr(a, col_names, col_map, by, schema, params)
                    else:
                        raise ValueError("case_when default (non-tuple) must be the last argument")
            else:
                flat_args = list(node.args)
                if len(flat_args) % 2 == 1:
                    default_expr = _ast_to_polars_expr(flat_args.pop(), col_names, col_map, by, schema, params)
                for i in range(0, len(flat_args), 2):
                    c = _ast_to_polars_expr(flat_args[i], col_names, col_map, by, schema, params)
                    v = _ast_to_polars_expr(flat_args[i + 1], col_names, col_map, by, schema, params)
                    pairs.append((c, v))

            if not pairs:
                raise ValueError("case_when expects at least one (condition, value) pair")

            any_str = any(
                (
                    isinstance(a, ast.Tuple)
                    and len(a.elts) == 2
                    and isinstance(a.elts[1], ast.Constant)
                    and isinstance(a.elts[1].value, str)
                )
                for a in node.args
            ) or any(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in node.args)
            if any_str:
                pairs = [(c, v.cast(pl.String) if hasattr(v, "cast") else v) for c, v in pairs]
                if hasattr(default_expr, "cast"):
                    default_expr = default_expr.cast(pl.String)

            first_c, first_v = pairs[0]
            when_chain: Any = pl.when(first_c).then(first_v)
            for c, v in pairs[1:]:
                when_chain = when_chain.when(c).then(v)
            expr = when_chain.otherwise(default_expr)
            return expr.over(by) if by else expr

        # 5. if_else
        if func_name == "if_else":
            if len(node.args) != 3:
                raise TypeError(
                    f"if_else requires exactly 3 arguments (condition, if_true, if_false), got {len(node.args)}"
                )
            c = _ast_to_polars_expr(node.args[0], col_names, col_map, by, schema, params)
            t = _ast_to_polars_expr(node.args[1], col_names, col_map, by, schema, params)
            f = _ast_to_polars_expr(node.args[2], col_names, col_map, by, schema, params)
            if (isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)) or (
                isinstance(node.args[2], ast.Constant) and isinstance(node.args[2].value, str)
            ):
                t = t.cast(pl.String) if hasattr(t, "cast") else t
                f = f.cast(pl.String) if hasattr(f, "cast") else f
            expr = pl.when(c).then(t).otherwise(f)
            return expr.over(by) if by else expr

        # 6. cut(x, breaks, labels=None, left_closed=False) & qcut(x, quantiles, labels=None, left_closed=False, allow_duplicates=True)
        if func_name in ("cut", "qcut"):
            if len(node.args) < 1:
                raise TypeError(f"{func_name}() requires at least 2 arguments (column, {'breaks' if func_name == 'cut' else 'quantiles'})")
            target = _ast_to_polars_expr(node.args[0], col_names, col_map, by, schema, params)
            if _is_float_or_numeric_expr(node.args[0], schema):
                target = target.fill_nan(None)

            def _eval_lit(arg_node: ast.AST, arg_name: str) -> Any:
                try:
                    return ast.literal_eval(arg_node)
                except Exception as exc:
                    raise ValueError(f"{func_name}(): '{arg_name}' must be a literal value") from exc

            kw_map: dict[str, Any] = {}
            valid_kws = (
                {"breaks", "labels", "left_closed"}
                if func_name == "cut"
                else {"quantiles", "labels", "left_closed", "allow_duplicates"}
            )
            for kw in node.keywords:
                if kw.arg not in valid_kws:
                    raise TypeError(f"{func_name}() got an unexpected keyword argument '{kw.arg}'")
                kw_map[kw.arg] = _eval_lit(kw.value, kw.arg)

            pos_extra = node.args[1:]
            if func_name == "cut":
                if len(pos_extra) > 3:
                    raise TypeError(f"cut() takes at most 4 positional arguments, got {len(node.args)}")
                breaks_val = _eval_lit(pos_extra[0], "breaks") if len(pos_extra) >= 1 else kw_map.get("breaks")
                labels_val = _eval_lit(pos_extra[1], "labels") if len(pos_extra) >= 2 else kw_map.get("labels")
                left_closed_val = (
                    _eval_lit(pos_extra[2], "left_closed")
                    if len(pos_extra) >= 3
                    else kw_map.get("left_closed", False)
                )
                if not isinstance(breaks_val, (list, tuple)) or not breaks_val:
                    raise ValueError(
                        "cut(): 'breaks' must be a non-empty list of numbers, e.g. cut(age, [18, 35, 65])"
                    )
                breaks_list: list[float] = []
                for b in breaks_val:
                    if isinstance(b, bool) or not isinstance(b, (int, float)):
                        raise ValueError(f"cut(): all breaks must be numeric, got {b!r}")
                    breaks_list.append(float(b))
                if any(breaks_list[i] >= breaks_list[i + 1] for i in range(len(breaks_list) - 1)):
                    raise ValueError(f"cut(): 'breaks' must be strictly increasing, got {breaks_list}")
                labels_list: list[str] | None = None
                if labels_val is not None:
                    if not isinstance(labels_val, (list, tuple)):
                        raise ValueError("cut(): 'labels' must be a list of strings")
                    labels_list = [str(lb) for lb in labels_val]
                    expected_n = len(breaks_list) + 1
                    if len(labels_list) != expected_n:
                        raise ValueError(
                            f"cut(): expected {expected_n} labels for {len(breaks_list)} breaks "
                            f"(k breaks define k+1 bins: (-inf, b1], ..., (bk, +inf)), got {len(labels_list)}"
                        )
                expr = target.cut(
                    breaks_list,
                    labels=labels_list,
                    left_closed=bool(left_closed_val),
                ).cast(pl.String)
                return expr.over(by) if by else expr

            # qcut
            if len(pos_extra) > 4:
                raise TypeError(f"qcut() takes at most 5 positional arguments, got {len(node.args)}")
            q_val = _eval_lit(pos_extra[0], "quantiles") if len(pos_extra) >= 1 else kw_map.get("quantiles")
            labels_val = _eval_lit(pos_extra[1], "labels") if len(pos_extra) >= 2 else kw_map.get("labels")
            left_closed_val = (
                _eval_lit(pos_extra[2], "left_closed")
                if len(pos_extra) >= 3
                else kw_map.get("left_closed", False)
            )
            allow_dups_val = (
                _eval_lit(pos_extra[3], "allow_duplicates")
                if len(pos_extra) >= 4
                else kw_map.get("allow_duplicates", True)
            )
            q_arg: int | list[float]
            expected_q_labels: int
            if isinstance(q_val, int) and not isinstance(q_val, bool):
                if q_val < 2:
                    raise ValueError(f"qcut(): integer 'quantiles' must be >= 2, got {q_val}")
                q_arg = q_val
                expected_q_labels = q_val
            elif isinstance(q_val, (list, tuple)) and q_val:
                probs: list[float] = []
                for p in q_val:
                    if isinstance(p, bool) or not isinstance(p, (int, float)) or not (0.0 < float(p) < 1.0):
                        raise ValueError(f"qcut(): quantile probabilities must be strictly between 0 and 1, got {p!r}")
                    probs.append(float(p))
                if any(probs[i] >= probs[i + 1] for i in range(len(probs) - 1)):
                    raise ValueError(f"qcut(): quantile probabilities must be strictly increasing, got {probs}")
                q_arg = probs
                expected_q_labels = len(probs) + 1
            else:
                raise ValueError(
                    "qcut(): 'quantiles' must be an integer >= 2 (e.g. 4) or a list of probabilities (e.g. [0.25, 0.5, 0.75])"
                )
            q_labels_list: list[str] | None = None
            if labels_val is not None:
                if not isinstance(labels_val, (list, tuple)):
                    raise ValueError("qcut(): 'labels' must be a list of strings")
                q_labels_list = [str(lb) for lb in labels_val]
                if len(q_labels_list) != expected_q_labels:
                    raise ValueError(
                        f"qcut(): expected {expected_q_labels} labels for quantiles={q_val!r}, got {len(q_labels_list)}"
                    )
            expr = target.qcut(
                q_arg,
                labels=q_labels_list,
                left_closed=bool(left_closed_val),
                allow_duplicates=bool(allow_dups_val),
            ).cast(pl.String)
            return expr.over(by) if by else expr

        args = [_ast_to_polars_expr(a, col_names, col_map, by, schema, params) for a in node.args]

        agg_map = {
            "sum": lambda e: e.sum(),
            "mean": lambda e: e.mean(),
            "median": lambda e: e.median(),
            "min": lambda e: e.min(),
            "max": lambda e: e.max(),
            "std": lambda e: e.std(),
            "var": lambda e: e.var(),
            "rank": lambda e: e.rank(),
            "first": lambda e: e.first(),
            "last": lambda e: e.last(),
            "cumsum": lambda e: e.cum_sum(),
            "cum_sum": lambda e: e.cum_sum(),
            "cummax": lambda e: e.cum_max(),
            "cum_max": lambda e: e.cum_max(),
            "cummin": lambda e: e.cum_min(),
            "cum_min": lambda e: e.cum_min(),
            "cumprod": lambda e: e.cum_prod(),
            "cum_prod": lambda e: e.cum_prod(),
        }
        if func_name in agg_map and len(args) == 1:
            expr = agg_map[func_name](args[0])
            return expr.over(by) if by else expr
        if func_name in ROLLING_METHODS and len(node.args) >= 1:
            target_expr = _ast_to_polars_expr(node.args[0], col_names, col_map, by, schema, params)
            window, min_p, center = _parse_rolling_params(node.args[1:], node.keywords)
            pl_m = ROLLING_METHODS[func_name]
            expr = _call_polars_rolling(target_expr, pl_m, window, min_p, center)
            return expr.over(by) if by else expr
        if func_name == "count" and len(args) == 1:
            expr = args[0].count()
            return expr.over(by) if by else expr
        if func_name in ("len", "count") and len(args) == 0:
            expr = pl.len()
            return expr.over(by) if by else expr
        if func_name == "shift" and len(args) >= 1:
            shift_n = 1
            if len(node.args) > 1:
                arg1 = node.args[1]
                if isinstance(arg1, ast.Constant) and isinstance(arg1.value, (int, float)):
                    shift_n = int(arg1.value)
                elif (
                    isinstance(arg1, ast.UnaryOp)
                    and isinstance(arg1.op, ast.USub)
                    and isinstance(arg1.operand, ast.Constant)
                    and isinstance(arg1.operand.value, (int, float))
                ):
                    shift_n = -int(arg1.operand.value)
            expr = args[0].shift(shift_n)
            return expr.over(by) if by else expr
        if func_name == "lead" and len(args) >= 1:
            shift_val = node.args[1].value if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) else 1
            shift_n = int(shift_val) if isinstance(shift_val, (int, float)) else 1
            expr = args[0].shift(-shift_n)
            return expr.over(by) if by else expr
        if func_name == "lag" and len(args) >= 1:
            shift_val = node.args[1].value if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) else 1
            shift_n = int(shift_val) if isinstance(shift_val, (int, float)) else 1
            expr = args[0].shift(shift_n)
            return expr.over(by) if by else expr
        if func_name == "round":
            dec = 0
            if len(node.args) > 1:
                a1 = node.args[1]
                if isinstance(a1, ast.Constant) and isinstance(a1.value, (int, float)):
                    dec = int(a1.value)
                elif (
                    isinstance(a1, ast.UnaryOp)
                    and isinstance(a1.op, ast.USub)
                    and isinstance(a1.operand, ast.Constant)
                    and isinstance(a1.operand.value, (int, float))
                ):
                    dec = -int(a1.operand.value)
            if dec < 0:
                factor = 10.0 ** (-dec)
                return (args[0] / factor).round(0) * factor
            return args[0].round(dec)
        if func_name == "abs" and len(args) == 1:
            return args[0].abs()
        if func_name == "sqrt" and len(args) == 1:
            return args[0].sqrt()
        if func_name == "log" and len(args) == 1:
            return args[0].log()
        if func_name == "exp" and len(args) == 1:
            return args[0].exp()
        if func_name == "floor" and len(args) == 1:
            return args[0].floor()
        if func_name == "ceil" and len(args) == 1:
            return args[0].ceil()
        if func_name == "coalesce":
            return pl.coalesce(args)
        if func_name == "fillna" and len(node.args) >= 2:
            target_expr = _ast_to_polars_expr(node.args[0], col_names, col_map, by, schema, params)
            val_expr = _ast_to_polars_expr(node.args[1], col_names, col_map, by, schema, params)
            for kw in node.keywords:
                if kw.arg in ("nans", "fill_nans", "drop_nans"):
                    raise ValueError(
                        "fillna(): 'nans' is retired. Pytae normalizes all missing and non-finite values to null uniformly."
                    )
            if len(node.args) > 2 and isinstance(node.args[2], ast.Constant):
                raise ValueError(
                    "fillna(): 'nans' is retired. Pytae normalizes all missing and non-finite values to null uniformly."
                )
            is_float = _is_float_or_numeric_expr(node.args[0], schema)
            if is_float:
                expr = target_expr.fill_nan(val_expr).fill_null(val_expr)
            else:
                expr = target_expr.fill_null(val_expr)
            return expr.over(by) if by else expr
        if func_name == "n":
            raise ValueError(
                "n() is not supported in expressions; in line with 'one and only one obvious way', use canonical 'count()'."
            )
        if func_name == "date" and len(args) >= 1:
            arg_type = schema.get(node.args[0].id) if schema and isinstance(node.args[0], ast.Name) else None
            if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                expr = args[0].str.to_date(str(node.args[1].value))
            elif arg_type == pl.Date:
                expr = args[0]
            elif isinstance(arg_type, pl.Datetime) or arg_type == pl.Datetime:
                expr = args[0].dt.date()
            else:
                expr = args[0].str.to_datetime(strict=False).dt.date()
            return expr.over(by) if by else expr
        if func_name in ("datetime", "timestamp") and len(args) >= 1:
            arg_type = schema.get(node.args[0].id) if schema and isinstance(node.args[0], ast.Name) else None
            if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                expr = args[0].str.to_datetime(str(node.args[1].value))
            elif isinstance(arg_type, pl.Datetime) or arg_type == pl.Datetime:
                expr = args[0]
            elif arg_type == pl.Date:
                expr = args[0].cast(pl.Datetime())
            else:
                expr = args[0].str.to_datetime(strict=False)
            return expr.over(by) if by else expr
        if func_name in _DTYPE_MAP and len(args) == 1:
            expr = args[0].cast(_DTYPE_MAP[func_name])
            return expr.over(by) if by else expr
        if func_name in ("is_null", "isna") and len(args) == 1:
            expr = args[0].is_null()
            return expr.over(by) if by else expr
        if func_name in ("is_not_null", "notna") and len(args) == 1:
            expr = args[0].is_not_null()
            return expr.over(by) if by else expr
        if func_name in ("is_nan", "isnan") and len(args) == 1:
            raise ValueError(
                "filter(): 'is_nan()' is retired in favor of canonical 'is_null()'. "
                "Pytae normalizes all missing and non-finite values to null uniformly."
            )
        if func_name in ("is_not_nan", "not_nan") and len(args) == 1:
            raise ValueError(
                "filter(): 'is_not_nan()' is retired in favor of canonical 'is_not_null()'. "
                "Pytae normalizes all missing and non-finite values to null uniformly."
            )

    raise ValueError(f"Unsupported AST node: {type(node)}")


def mutate_polars(
    df: pl.DataFrame,
    parsed_spec: dict[str, Any],
    by: list[str] | None = None,
    params: dict[str, Any] | None = None,
    dropna: bool = False,
) -> pl.DataFrame:
    """Evaluate mutate expressions on a Polars DataFrame using native Polars vectorization."""
    cur = df
    for raw_col, raw_val in parsed_spec.items():
        cur_cols = set(_df_columns(cur))
        m_multi = re.match(r"^([^()]*)\(([^()]*)\)([^()]*)$", raw_col)
        if m_multi and isinstance(raw_val, str) and raw_col not in cur_cols:
            prefix, inner_spec, suffix = m_multi.groups()
            target_cols = _resolve_multi_target_cols(cur, inner_spec, by)
            expanded_pairs = [
                (f"{prefix}{tc}{suffix}", _replace_underscore_placeholder(raw_val, tc)) for tc in target_cols
            ]
        else:
            expanded_pairs = [(raw_col, raw_val)]

        for col_name, val in expanded_pairs:
            if isinstance(val, pl.Expr):
                cur = cur.with_columns(val.alias(col_name))
                continue
            if not isinstance(val, str):
                cur = cur.with_columns(pl.lit(val).alias(col_name))
                continue

            expr_str = val.strip()
            if "@" in expr_str:
                from pytae._parsing import _substitute_at_params

                expr_str = _substitute_at_params(expr_str, params, allow_callables=True)

            cur_cols = set(_df_columns(cur))
            safe_expr, col_map = _rewrite_col_refs(expr_str, cur_cols)
            try:
                parsed = ast.parse(safe_expr, mode="eval")
                expr = _ast_to_polars_expr(parsed, cur_cols, col_map, by=by, schema=_df_schema(cur), params=params)
                if dropna and by:
                    null_mask = pl.any_horizontal([pl.col(c).is_null() for c in by])
                    expr = pl.when(null_mask).then(pl.lit(None)).otherwise(expr)
                cur = cur.with_columns(expr.alias(col_name))
                if _df_schema(cur).get(col_name, pl.Null).is_float():
                    cur = cur.with_columns(pl.col(col_name).fill_nan(None).alias(col_name))
            except (pl.exceptions.InvalidOperationError, pl.exceptions.ComputeError) as exc:
                msg = str(exc).lower()
                if any(
                    term in msg
                    for term in (
                        "unsupported",
                        "cannot",
                        "arithmetic",
                        "operator",
                        "divide",
                        "division",
                        "add",
                        "sub",
                        "mul",
                    )
                ):
                    raise TypeError(str(exc)) from exc
                raise
    return cur
