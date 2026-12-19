"""Record what a long task did, so failures stay visible."""

from contextlib import contextmanager

from megam.db.store import Store


class JobLog:
    def __init__(self):
        self.errors: list[str] = []


@contextmanager
def job(store: Store, kind: str, album_id: int | None = None, source_url: str | None = None):
    job_id = store.add_job(kind, album_id, source_url)
    store.set_job(job_id, "running")
    log = JobLog()
    try:
        yield log
    except (KeyboardInterrupt, InterruptedError):
        store.set_job(job_id, "failed", "cancelled")
        raise
    except BaseException as error:
        store.set_job(job_id, "failed", str(error) or type(error).__name__)
        raise
    if log.errors:
        store.set_job(job_id, "failed", "; ".join(log.errors))
    else:
        store.set_job(job_id, "done")
