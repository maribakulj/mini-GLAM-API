"""The operator's dashboard: seven zones of measured indicators (spec V1 §13.1, L6-d).

* :mod:`app.dashboard.models` — indicators, zones, the rules they obey;
* :mod:`app.dashboard.readings` — what is measured, and the only reads;
* :mod:`app.dashboard.zones`, :mod:`app.dashboard.zones_ops` — the zones,
  pure functions of the readings;
* :mod:`app.dashboard.service` — the page's and the API's entry points,
  and the level C acknowledgement;
* :mod:`app.dashboard.text`, :mod:`app.dashboard.messages` — the words,
  in English and in French.

Kept free of imports here: :mod:`app.i18n` loads the messages module.
"""
