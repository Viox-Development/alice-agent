import os
import sys

# numpy's OpenBLAS reserves a buffer per core at import (~360 MB of committed memory on 12 cores) for maths ALICE
# barely does; 4 threads keeps it near 100 MB. Set before anything imports numpy; a user's own value wins.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")

from alice.cli import main  # noqa: E402

sys.exit(main())
