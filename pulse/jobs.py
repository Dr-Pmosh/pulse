"""Background jobs, so Pulse can do several things at once without freezing.

Each job runs in its own thread and reports progress; the sidebar shows what's running.
"""
import itertools
import threading
import time
import traceback

_ids = itertools.count(1)
_lock = threading.Lock()
JOBS = {}
KEEP_DONE = 120  # seconds a finished job stays visible


class Job:
    def __init__(self, kind, label):
        self.id = next(_ids)
        self.kind, self.label = kind, label
        self.state, self.progress, self.detail = "running", None, ""
        self.result, self.error, self.cancelled = None, None, False
        self.started, self.finished = time.time(), None

    def update(self, progress=None, detail=None):
        if progress is not None:
            self.progress = max(0.0, min(1.0, progress))
        if detail is not None:
            self.detail = detail
        if self.cancelled:
            raise InterruptedError

    def as_dict(self):
        return {"id": self.id, "kind": self.kind, "label": self.label, "state": self.state, "progress": self.progress,
                "detail": self.detail, "error": self.error, "result": self.result,
                "started": int(self.started), "finished": int(self.finished) if self.finished else None}


def start(kind, label, fn, single=True):
    """Run fn(job) in the background. single=True: only one job of this kind at a time."""
    with _lock:
        if single:
            for j in JOBS.values():
                if j.kind == kind and j.state == "running":
                    return j
        job = Job(kind, label)
        JOBS[job.id] = job

    def run():
        try:
            job.result = fn(job)
            job.state = "done"
        except InterruptedError:
            job.state = "stopped"
        except Exception as e:
            job.state, job.error = "failed", str(e)[:300]
            traceback.print_exc()
        finally:
            job.finished = time.time()
            job.progress = 1.0 if job.state == "done" else job.progress

    threading.Thread(target=run, daemon=True, name=f"job-{kind}").start()
    return job


class track:
    """Show a short synchronous task (e.g. waiting for the password window) in the jobs list."""

    def __init__(self, kind, label):
        self.job = Job(kind, label)

    def __enter__(self):
        with _lock:
            JOBS[self.job.id] = self.job
        return self.job

    def __exit__(self, et, ev, tb):
        self.job.state = "failed" if et else "done"
        self.job.finished = time.time() - KEEP_DONE + 5  # drop from the list a few seconds later
        return False


def cancel(job_id):
    j = JOBS.get(job_id)
    if j and j.state == "running":
        j.cancelled = True
    return j.as_dict() if j else None


def latest(kind):
    js = [j for j in JOBS.values() if j.kind == kind]
    return max(js, key=lambda j: j.id).as_dict() if js else None


def listing(extra=()):
    now = time.time()
    with _lock:
        for k in [k for k, j in JOBS.items() if j.finished and now - j.finished > KEEP_DONE]:
            del JOBS[k]
        out = [j.as_dict() for j in sorted(JOBS.values(), key=lambda j: j.id)]
    return out + list(extra)
