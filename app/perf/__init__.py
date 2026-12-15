"""Performance runs on Silene's own store (decision I-14).

A deterministic synthetic catalogue (:mod:`app.perf.corpus`) is loaded
into a fresh store, served by a real ``uvicorn`` process, and driven at a
fixed request rate (:mod:`app.perf.bench`). The report gives the
configuration, cold and warm latencies and the server's memory. It is a
measurement on the machine that ran it, never a reference result:
``python -m app.perf --help``.
"""
