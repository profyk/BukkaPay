"""Type-check ratchet: CI fails if `mypy app` reports MORE errors than the recorded baseline, so the count can
only go down. When you fix some, lower the number in mypy-baseline.txt in the same change.

    python scripts/mypy_ratchet.py
"""
import pathlib
import re
import subprocess
import sys

root = pathlib.Path(__file__).resolve().parent.parent
baseline = int((root / "mypy-baseline.txt").read_text().split()[0])
out = subprocess.run([sys.executable, "-m", "mypy", "app"], cwd=root, capture_output=True, text=True).stdout
m = re.search(r"Found (\d+) errors?", out)
count = int(m.group(1)) if m else (0 if "Success" in out else -1)
if count < 0:
    print(out[-3000:])
    sys.exit("mypy did not run")
print(f"mypy errors: {count} (baseline {baseline})")
if count > baseline:
    new = [ln for ln in out.splitlines() if ": error:" in ln]
    print("\n".join(new[-40:]))
    sys.exit(f"Type errors went UP from {baseline} to {count}: fix the new ones (listed above).")
if count < baseline:
    print(f"Nice: {baseline - count} fewer. Lower backend/mypy-baseline.txt to {count} in this change.")
