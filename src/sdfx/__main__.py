# -*- coding: utf-8 -*-
import sys

from .cli import main
from .console import enable_utf8

if __name__ == "__main__":
    enable_utf8()
    sys.exit(main())
