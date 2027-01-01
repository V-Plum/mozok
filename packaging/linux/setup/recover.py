"""An update was cut short: bring the old version back (AH-318).

mozok-rollback.service runs this while the system works; mozok-recover.service, with --boot, before Mozok starts.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import change                        # noqa: E402
import record                        # noqa: E402
from words import main               # noqa: E402

if __name__ == "__main__":
    lock = record.alone()
    main(lambda argv: change.back(boot="--boot" in argv) and 0)
