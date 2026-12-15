"""Share public balance and price snapshots with sandboxed browser extensions."""
import os
import shutil
from pathlib import Path


def mirror(source):
    for browser in ("brave", "chromium", "firefox"):
        common = Path.home() / "snap" / browser / "common"
        if not common.is_dir():
            continue
        target_dir = common / "OneWallet"
        target_dir.mkdir(mode=0o700, exist_ok=True)
        target = target_dir / source.name
        temp = target.with_suffix(".tmp")
        shutil.copyfile(source, temp)
        os.chmod(temp, 0o600)
        os.replace(temp, target)
