#!/usr/bin/env python3
"""fade 의 테스트를 모듈(tests/test*.py)마다 따로 프로세스로 띄워 나눠 돌린다.

모듈마다 `python -m unittest discover -s <폴더> -p <모듈 파일>` 를 새 프로세스로 돌린다. 한 줄로 돌던
`python -m unittest discover -s tests` 와 같은 방식으로 찾고 부르되, 모듈끼리 환경 변수, 현재 폴더,
helpers 가 만드는 임시 폴더(가짜 gh 를 두는 곳)를 나눠 갖지 않는다. 하나라도 실패하면 0 이 아닌 코드로 끝나고,
실패한 모듈의 출력 전체를 그대로 보인다.

  python3 tests/run.py        모듈마다 한 줄씩 결과를 찍는다
  python3 tests/run.py -v     통과한 모듈의 테스트 이름과 출력까지 찍는다
  python3 tests/run.py -j 1   동시에 돌리는 프로세스 수(기본: CPU 수)
"""
import argparse
import concurrent.futures
import fnmatch
import os
import re
import subprocess
import sys
import time


def run_module(folder, name, verbose):
    start = time.monotonic()
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", folder, "-p", name]
                       + (["-v"] if verbose else []), capture_output=True, text=True)
    # unittest 는 결과를 stderr 에 쓴다. 테스트가 stdout 에 찍은 같은 꼴의 줄에 속지 않게 stderr 의 마지막 줄을 센다
    ran = re.findall(r"^Ran (\d+) tests? in", r.stderr, re.M)
    return name, r.returncode, int(ran[-1]) if ran else 0, time.monotonic() - start, r.stdout + r.stderr


def main():
    p = argparse.ArgumentParser(description="fade 의 테스트를 모듈마다 따로 프로세스로 나눠 돌린다.")
    p.add_argument("-v", "--verbose", action="store_true", help="통과한 모듈의 출력도 찍는다")
    p.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1, help="동시에 돌리는 프로세스 수")
    p.add_argument("--dir", default=os.path.dirname(os.path.abspath(__file__)), help="테스트 폴더")
    a = p.parse_args()

    names = [n for n in os.listdir(a.dir) if fnmatch.fnmatch(n, "test*.py")]
    if not names:
        print("테스트 모듈이 없다: %s" % a.dir)
        return 1
    # 큰 모듈이 오래 걸린다. 먼저 띄워 마지막에 혼자 남지 않게 한다
    names.sort(key=lambda n: -os.path.getsize(os.path.join(a.dir, n)))

    workers = max(1, min(a.jobs, len(names)))
    start = time.monotonic()
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = [pool.submit(run_module, a.dir, n, a.verbose) for n in names]
        for job in concurrent.futures.as_completed(jobs):
            name, code, ran, took, out = job.result()
            results.append((name, code, ran, out))
            print("%-4s %-28s %4d tests %6.1fs" % ("ok" if code == 0 else "FAIL", name[:-3], ran, took), flush=True)
            if a.verbose:
                print(out, flush=True)

    failed = sorted((n, out) for n, code, _, out in results if code != 0)
    if not a.verbose:
        for name, out in failed:
            print("\n" + "=" * 70 + "\n%s 의 출력\n" % name[:-3] + "=" * 70 + "\n" + out, flush=True)
    total = sum(ran for _, _, ran, _ in results)
    print("-" * 70)
    print("Ran %d tests in %.1fs (모듈 %d개, 프로세스 %d개)" % (total, time.monotonic() - start, len(names), workers))
    if failed:
        print("FAILED (모듈: %s)" % ", ".join(n[:-3] for n, _ in failed))
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
