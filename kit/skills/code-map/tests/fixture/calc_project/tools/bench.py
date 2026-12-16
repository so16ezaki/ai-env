"""開発用の簡易計測（地図の対象外）。"""
import time

from report import render_result

start = time.perf_counter()
for _ in range(1000):
    render_result("1+2*3")
print(f"{time.perf_counter() - start:.3f}s")
