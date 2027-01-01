"""插件 API 版本范围校验（基于现有 semver_util，不新增依赖）。"""

from __future__ import annotations

from app.utils.semver_util import is_less_than, version_sort_key


def _cmp(a: str, op: str, b: str) -> bool:
    if op in (">=", "=>"):
        return version_sort_key(a) >= version_sort_key(b)
    if op in ("<=", "=<"):
        return version_sort_key(a) <= version_sort_key(b)
    if op == ">":
        return is_less_than(b, a)
    if op == "<":
        return is_less_than(a, b)
    if op in ("==", "="):
        return version_sort_key(a) == version_sort_key(b)
    if op == "!=":
        return version_sort_key(a) != version_sort_key(b)
    return False


def satisfies_range(version: str, spec: str, *, default: str = ">=1.0,<2.0") -> bool:
    """判断 version 是否满足 ``>=1.0,<2.0`` 这类逗号分隔范围。"""
    text = (spec or default or "").strip() or default
    version = (version or "").strip()
    if not version:
        return False
    clauses = [part.strip() for part in text.split(",") if part.strip()]
    if not clauses:
        return True
    for clause in clauses:
        op = ""
        bound = clause
        for candidate in (">=", "<=", "!=", "==", "=>", "=<", ">", "<", "="):
            if clause.startswith(candidate):
                op = candidate
                bound = clause[len(candidate) :].strip()
                break
        if not op:
            op = "=="
            bound = clause
        if not _cmp(version, op, bound):
            return False
    return True
