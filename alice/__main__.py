import os
import sys

# numpy's OpenBLAS reserves a buffer per core at import (~360 MB of committed memory on 12 cores) for maths ALICE
# barely does; 4 threads keeps it near 100 MB. Set before anything imports numpy; a user's own value wins.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")

if sys.argv[1:] in (["app"], ["app", "--child"]):
    # Only the window when the core serves the app: the full command line (agent, providers, tools) isn't loaded
    # into a process that stays open all day (#1175). None: the core can't, the app is set up the old way below.
    from alice.app.attach import main as attached

    child = sys.argv[2:] == ["--child"]
    rc = attached(child=child)
    if rc is not None or child:  # the core's window never sets the app up itself (#1198)
        sys.exit(1 if rc is None else rc)

if len(sys.argv) == 6 and sys.argv[1:3] == ["hud", "--port"] and sys.argv[4] == "--parent":
    # The HUD that ALICE starts for herself: it only draws, and the user is waiting for the first thing it draws.
    from alice.hud.child import main as draws

    sys.exit(draws(sys.argv[3], sys.argv[5]))

from alice.cli import main  # noqa: E402

sys.exit(main())
