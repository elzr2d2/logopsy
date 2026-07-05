"""PostToolUse hook: run the suite after any edit under src/logopsy/.

Exit 0 = silent pass. Exit 2 = feed failing output back to Claude so the
regression is visible immediately, without blocking the edit itself.
"""

import json
import subprocess
import sys


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError):
        return 0
    path = str((payload.get("tool_input") or {}).get("file_path", ""))
    if "src/logopsy/" not in path.replace("\\", "/"):
        return 0
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--tb=line"],
        capture_output=True,
        text=True,
        timeout=120,
        stdin=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        tail = (result.stdout or "")[-3000:] + (result.stderr or "")[-1000:]
        print(f"pytest failed after this edit:\n{tail}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
