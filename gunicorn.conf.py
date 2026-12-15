# Gunicorn configuration for wpaste.
#
# wpaste keeps per-process in-memory state: each board's `last_update` clock,
# which pages poll at /last-update, and the TSVZ-backed `mainIndex`. With more than one
# worker, each process would have its own copy, so:
#   - clients polling worker B never see messages posted to worker A, and
#   - multiple processes writing the same mainIndex.tsv can clobber each other.
#
# It must therefore run as a SINGLE worker. Use threads (not workers) for
# concurrency. Gunicorn auto-loads this file when run from this directory:
#     gunicorn app:app
#
# If you ever need multiple workers, the shared state must first be moved out
# of process (e.g. a shared store), otherwise updates and the index will break.
#
# Threads: 32. An open board's poll of /last-update may be held until the
# board changes, at most 25 s (app.py, HeldPolls), one thread each: the 8
# threads every request shared before held polls stay kept for every other
# request, and the 24 past them hold polls, one per visible tab of the site
# (past them a tab polls every 5 s, as before). 24 held polls cost under
# 1 MiB of memory (measured: +712 kB) and no CPU we could measure. A --threads
# on gunicorn's command line wins over this file: the app then holds
# threads - 8 polls, and none at 8 or fewer.

workers = 1
threads = 32
bind = "127.0.0.1:8000"


def post_worker_init(worker):
    '''Runs in the worker once the app is loaded. The thread count reaches the
    app only this way (serve_held_polls; without it, as under flask run, no
    poll is held). And a stop ends every held poll at once: gunicorn joins its
    threads at exit, so a stop would otherwise wait out the longest hold (23 s
    measured), past systemd's kill after the example unit's TimeoutStopSec=5.
    TERM (systemd's and docker's stop), INT (Ctrl+C) and QUIT (a quick stop)
    each run app.held_polls.end(), then the handler gunicorn's worker installed
    before this hook.'''
    import signal
    import app          # the module gunicorn has just loaded as app:app

    app.serve_held_polls(worker.cfg.threads)

    def chain(previous):
        def stop(sig, frame):
            app.held_polls.end()
            previous(sig, frame)
        return stop

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGQUIT):
        signal.signal(sig, chain(signal.getsignal(sig)))
