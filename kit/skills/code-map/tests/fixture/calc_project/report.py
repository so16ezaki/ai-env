"""計算結果を人が読む形に整える。"""

from evaluator import evaluate


def render_result(expression):
    value = evaluate(expression)
    return f"{expression} = {value}"


def to_html(expression):
    # 埋め込み用：引用符と </script> を含む行（表示が壊れないかの確認用）
    body = render_result(expression).replace("<", "&lt;")
    return '<script>var r = "' + body + '";</script>'
