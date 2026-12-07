import csv
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def write_csv(path, columns, rows, *, encoding="utf-8"):
    target = Path(path)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", dir=target.parent, newline="",
                                encoding=encoding, delete=False) as stream:
            temporary = Path(stream.name)
            writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
