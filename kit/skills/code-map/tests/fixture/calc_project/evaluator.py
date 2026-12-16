"""字句を読み、掛け算・割り算を先に計算する。"""

from tokenizer import tokenize


def evaluate(expression):
    tokens = tokenize(expression)
    value, rest = _sum(tokens)
    if rest:
        raise ValueError("式の終わりが不正です")
    return value


def _sum(tokens):
    value, tokens = _product(tokens)
    while tokens and tokens[0] in ("+", "-"):
        op, tokens = tokens[0], tokens[1:]
        right, tokens = _product(tokens)
        value = value + right if op == "+" else value - right
    return value, tokens


def _product(tokens):
    value, tokens = _atom(tokens)
    while tokens and tokens[0] in ("*", "/"):
        op, tokens = tokens[0], tokens[1:]
        right, tokens = _atom(tokens)
        value = value * right if op == "*" else value / right
    return value, tokens


def _atom(tokens):
    if not tokens:
        raise ValueError("式が途中で終わっています")
    head, rest = tokens[0], tokens[1:]
    if head == "(":
        value, rest = _sum(rest)
        if not rest or rest[0] != ")":
            raise ValueError("閉じかっこがありません")
        return value, rest[1:]
    if isinstance(head, int):
        return head, rest
    raise ValueError(f"数が必要です: {head!r}")
