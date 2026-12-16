"""式の文字列を数と記号の並び（字句）に分ける。"""

OPERATORS = "+-*/()"


def tokenize(expression):
    tokens = []
    number = ""
    for ch in expression:
        if ch.isdigit():
            number += ch
            continue
        if number:
            tokens.append(int(number))
            number = ""
        if ch in OPERATORS:
            tokens.append(ch)
        elif not ch.isspace():
            raise ValueError(f"使えない文字です: {ch!r}")
    if number:
        tokens.append(int(number))
    return tokens
