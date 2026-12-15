"""Briefcase entry package of the Silene desktop bundle (lot L7-d).

Briefcase runs the module named after the app (``python -m silene``)
and requires a source package of that name. The launcher itself is
:mod:`app.desktop`; this package only hands over to it, so the bundle
and ``silene-desktop`` share one code path. It is not part of the wheel.
"""
