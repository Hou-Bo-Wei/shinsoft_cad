"""Allow running the package with ``python -m shincad``."""

import sys

from shincad.app import main

if __name__ == "__main__":
    sys.exit(main())
