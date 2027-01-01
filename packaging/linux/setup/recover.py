"""What mozok-recover.service runs when an update was cut short: bring the old version back (AH-318)."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import change                        # noqa: E402
import record                        # noqa: E402
from words import main               # noqa: E402

if __name__ == "__main__":
    lock = record.alone()
    main(lambda argv: change.back() and 0)
