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
# threads every request shared before held polls stay kept for every request
# that is not a held poll, and the 24 past them hold polls, one per visible tab
# of the site (past them a tab polls every 5 s, as before). 24 held polls cost
# +712 kB of the worker's VmRSS (measured 2026-12-15 in a throwaway container,
# host load 4 to 8) and no CPU we could measure. A --threads on gunicorn's
# command line, or in GUNICORN_CMD_ARGS, wins over this file: the app then
# holds threads - 8 polls, and none at 8 or fewer.

workers = 1
threads = 32
bind = "127.0.0.1:8000"


def post_worker_init(worker):
    '''Runs in the worker once the app is loaded. The thread count reaches the
    app only this way (serve_held_polls; without it, as under flask run, no
    poll is held). And a stop ends every held poll at once. Without it a stop
    waits for the rest of a hold, up to 25 s: under TERM the worker's graceful
    stop waits for every open connection (up to graceful_timeout), and under
    INT and QUIT the worker leaves by sys.exit and Python joins the pool's
    threads. Measured 2026-12-15 (one poll held, from the signal to the
    container's end): with a client that left no connection open, TERM 0.3 s
    and INT 0.4 s with the chain, and 24 s for both without it; with a client
    that asked again at once on its kept-alive connection and no chain, INT
    24 s and TERM 30 s (the graceful stop held that connection up to
    graceful_timeout), past systemd's kill after the example unit's
    TimeoutStopSec=5. With the chain and a browser page open on the server,
    TERM took 2.2 s (a stopping gthread worker keeps idle kept-alive
    connections for up to STOP_KEEPALIVE_LINGER, 2.0 s).
    TERM (systemd's and docker's stop), INT (Ctrl+C) and QUIT (a quick stop)
    each run app.held_polls.end(), then, whatever end() did, the handler
    gunicorn's worker installed before this hook (it raises SystemExit for
    INT and QUIT, so it has to come second). With no slots (--threads 8 or
    fewer on gunicorn's command line or in GUNICORN_CMD_ARGS) no poll is held,
    there is nothing to end, and the handlers stay gunicorn's.'''
    import signal
    import app          # the module gunicorn has just loaded as app:app

    if not app.serve_held_polls(worker.cfg.threads):
        return

    def chain(previous):
        def stop(sig, frame):
            try:
                app.held_polls.end()
            finally:
                previous(sig, frame)
        return stop

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGQUIT):
        signal.signal(sig, chain(signal.getsignal(sig)))
