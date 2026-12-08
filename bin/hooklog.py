#!/usr/bin/env python3
"""`hooklog.py` 를 경로 없이 부르게 하는 입구. 본체는 skills/hooklog/hooklog.py 다."""
import os
import runpy
import sys

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "hooklog", "hooklog.py")
sys.argv[0] = SCRIPT
runpy.run_path(SCRIPT, run_name="__main__")
