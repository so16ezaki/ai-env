"""電卓のコマンド入口。"""
import sys

from report import render_result


def main(argv):
    if len(argv) < 2:
        print('使い方: python cli.py "1+2*3"')
        return 2
    print(render_result(argv[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
