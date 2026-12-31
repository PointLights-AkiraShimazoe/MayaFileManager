import faulthandler, sys, time
from _common import finish, tmpdir
from core import integrations
faulthandler.dump_traceback_later(8, repeat=True, file=sys.stdout)
m = integrations.get_manager()
for p in m.providers:
    t = time.monotonic()
    try:
        p.detect()
    except Exception as e:
        print("EXC", repr(e))
    print("diag detect", p.key, p.available, "%.1f" % (time.monotonic() - t), flush=True)
    if p.available:
        t = time.monotonic(); r = p.root_for(tmpdir())
        print("diag root_for", p.key, r, "%.1f" % (time.monotonic() - t), flush=True)
finish(False)
