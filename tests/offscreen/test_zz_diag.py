import os, sys, threading, time, traceback


def dump():
    for _ in range(2):
        time.sleep(9)
        f = sys._current_frames()
        for t in threading.enumerate():
            if t.name.startswith("mfm-integrations"):
                print("==", t.name)
                traceback.print_stack(f.get(t.ident), file=sys.stdout)
        sys.stdout.flush()
    os._exit(3)


threading.Thread(target=dump, daemon=True).start()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_threads_end  # noqa
