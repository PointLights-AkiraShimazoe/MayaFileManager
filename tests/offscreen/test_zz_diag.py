import faulthandler, sys, os, time
faulthandler.dump_traceback_later(20, exit=True, file=sys.stdout)
import runpy
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_threads_end.py"), run_name="__main__")
