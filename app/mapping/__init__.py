"""Mapping proposal from a sample of real records (lot L4-c, MAP-01, MAP-02, MAP-04).

* :mod:`app.mapping.sample` reads a bounded sample from a declared source,
  writing nothing;
* :mod:`app.mapping.profile` describes each field path of the sample;
* :mod:`app.mapping.proposal` proposes a rule per public field, with an
  explainable category (``profile_verified``, ``strong_heuristic``,
  ``ambiguous``, ``absent``) and never approves a field;
* :mod:`app.mapping.preview` maps the sample through a candidate mapping
  and reports what fails, before anything is applied;
* :mod:`app.mapping.service` ties them together for the admin API.
"""
