# -*- coding: utf-8 -*-
"""画面を待たせずに、順番どおりに仕事を行う «脇の車線»（2027-01-01）。

実機 2027-01-01 22:17: PC のディスクへの書き込みが止まり、コンパクトの記録を 1 行書く所（画面のスレッド）で
窓ごと固まった。ディスクも、他のプログラムも、いつ返事をしなくなるか分からない。

  * 仕事は車線のスレッドが 1 つずつ、頼まれた順に行う
  * 頼んだ側は短い間（wait 秒）だけ待つ。普段はその間に終わるので、これまでと同じに動く
  * 間に合わなければ待たずに戻る。仕事は消えず、返事が来た後に続きから進む
  * 車線が止まっている間に来た頼みは、まったく待たない（1 回ごとの待ちが積み重ならない）
"""
import atexit
import threading
import time
import weakref

IDLE_SEC = 30.0          # 仕事が無ければスレッドを終える（Maya の中で入れ直しても増えない）
EXIT_SEC = 3.0           # アプリが終わる時に、残りの書き込みを待つ上限

_lanes = weakref.WeakSet()


class _Job(object):
    __slots__ = ("fn", "done", "value", "error")

    def __init__(self, fn):
        self.fn, self.done, self.value, self.error = fn, threading.Event(), None, None


class Lane(object):
    """limit: 溜めておく仕事の上限。超えた分は捨てる（記録用。None なら捨てない）。"""

    def __init__(self, name, limit=None):
        self._name, self._limit = name, limit
        self._cv = threading.Condition()
        self._jobs, self._thread, self._late = [], None, False
        _lanes.add(self)

    def run(self, fn, wait=0.0):
        """(終わったか, 戻り値)。fn の例外は、待っている間に終わった時だけ、ここで上げる。"""
        if threading.current_thread() is self._thread:
            return True, fn()
        job = _Job(fn)
        with self._cv:
            if self._limit is not None and len(self._jobs) >= self._limit:
                return False, None
            self._jobs.append(job)
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, daemon=True, name=self._name)
                self._thread.start()
            self._cv.notify()
            if self._late:
                wait = 0.0
        if not job.done.wait(wait):
            with self._cv:
                # 待ち切れなかった。溜まった物が無くなるまで、次からは待たない
                self._late = wait > 0 and not job.done.is_set() or self._late
            return False, None
        if job.error is not None:
            raise job.error
        return True, job.value

    def waiting(self):
        """まだ始めていない仕事の数。"""
        with self._cv:
            return max(0, len(self._jobs) - 1)

    def late(self):
        """頼んだ仕事が時間内に終わらず、まだ片付いていない。"""
        return self._late

    def flush(self, wait):
        """残りが片付くまで、最大 wait 秒待つ。片付いたら True。"""
        end = time.monotonic() + wait
        while time.monotonic() < end:
            with self._cv:
                if not self._jobs:
                    return True
            time.sleep(0.01)
        with self._cv:
            return not self._jobs

    def _work(self):
        while True:
            with self._cv:
                while not self._jobs:
                    if not self._cv.wait(IDLE_SEC) and not self._jobs:
                        self._thread = None
                        return
                job = self._jobs[0]           # 終わるまで残す（flush が «片付いた» と間違えない）
            try:
                job.value = job.fn()
            except Exception as e:
                job.error = e
            with self._cv:
                self._jobs.pop(0)
                if not self._jobs:
                    self._late = False
                job.done.set()


@atexit.register
def _at_exit():
    end = time.monotonic() + EXIT_SEC
    for lane in list(_lanes):
        lane.flush(max(0.0, end - time.monotonic()))
