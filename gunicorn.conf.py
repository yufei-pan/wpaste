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
# Threads: 128, which the app splits (app.py, serve_threads):
#   -  8 for every request that waits on nobody, as before polls were held;
#   - 24 for polls of /last-update, each held until its board changes, at most
#     25 s (HeldPolls), one per visible tab of the site (past them a tab polls
#     every 5 s);
#   - 96 for the requests that go at their client's pace, uploads and downloads
#     (Transfers): three times all the threads there were (32) when one client
#     that stopped sending could still hold every one of them.
# A thread that waits costs little: 24 held polls cost +712 kB of the worker's
# VmRSS (measured 2026-12-15 in a throwaway container, host load 4 to 8) and
# no CPU we could measure, and gunicorn starts a thread only when it needs one.
# A --threads on gunicorn's command line, or in GUNICORN_CMD_ARGS, wins over
# this file; the app splits what it is given, and under 32 it does neither:
# no poll is held, and slow uploads can hold every thread.
#
# Let clients reach this port only through an HTTP proxy (nginx, frp, Caddy)
# or from this machine: a proxy passes on requests with their heads whole, and
# gunicorn itself waits for the rest of one that a client begins.

workers = 1
threads = 128
bind = "127.0.0.1:8000"


def post_fork(server, worker):
    '''Runs in the new worker before it loads the app, so before it has a second thread.

    glibc keeps memory that was freed, in the arena of the thread that had it, and makes up to eight arenas a core, so
    a worker with 128 threads stays as large as its busiest moment made it: after 96 answers of 5 MB, each made in a
    thread of its own, 855 to 1,598 MiB with 20 to 30 MiB of it in use. M_ARENA_MAX (-8 in <malloc.h>) holds it to two
    arenas, which the threads share: 104 to 123 MiB after the same (2026-12-25). A C library with no mallopt (musl,
    macOS) is left as it is.'''
    import ctypes

    mallopt = getattr(ctypes.CDLL(None), 'mallopt', None)
    if mallopt:
        mallopt(-8, 2)


def post_request(worker, req, environ, resp):
    '''Runs in a request's thread once its answer is sent, or the sending failed.'''
    import app

    app.finish_request(environ, resp)


def post_worker_init(worker):
    '''Runs in the worker once the app is loaded.

    First the limit on open files is raised as far as the service may (a soft
    limit of 1,024 is systemd's default, for programs that use select(), which
    gunicorn's worker doesn't): 1,000 connections and the files behind them
    pass it, and an accept() that fails for it ends the worker. The sweep and
    the lists' rebuild start with the server, not with its first request.

    Then the thread count, which reaches the app only this way (serve_threads;
    without it, as under flask run, no poll is held and no transfer counted).
    And a stop ends every held poll at once. Without it a stop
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
    INT and QUIT, so it has to come second). With no slots (under 32
    threads: a --threads on the command line or in GUNICORN_CMD_ARGS) no poll is held,
    there is nothing to end, and the handlers stay gunicorn's.'''
    import contextlib
    import resource
    import signal
    import app          # the module gunicorn has just loaded as app:app

    hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
    with contextlib.suppress(OSError, ValueError):      # a system that takes no such number keeps its limit
        resource.setrlimit(resource.RLIMIT_NOFILE, (hard, hard))

    app.start_background()
    if not app.serve_threads(worker.cfg.threads):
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
