# Using the public API

This guide is for whoever calls Silene: a portal, a partner, an
aggregator. Each instance describes itself in OpenAPI at
`/v1/openapi.json`, with the parameters its publication allows.

## Address and versions

Every public route starts with `/v1`. A change that breaks a client
gets a new version; the codes of the errors never change meaning. The
answers are JSON unless a format is asked.

## Access and keys

The institution chooses the access:

- **public:** anyone may search, without a key;
- **partners:** every call needs a partner key;
- **private:** only the keys allowed to preview.

A key travels in the `x-api-key` header. Each key has its capabilities
(`search`, `csv`, `oai`, `preview`) and may have its own quota. A key is
shown once, at its creation; Silene keeps only its fingerprint.

## Search

`GET /v1/search` takes:

- `q`: the words searched; `"…"` searches a phrase, `-` excludes a word, `|` means or; `*` and `~` are ordinary characters;
- `page` and `page_size`: the page; `page × page_size` stays within the
  depth of the security profile (2 000 by default), beyond which the
  answer is `400`;
- `sort`, `facet` (repeatable), `include_fields`;
- filters: `type`, `collection`, `language`, `institution`, `subject`,
  `date_from`, `date_to`, `has_digital`, `has_iiif`.

Any other parameter is refused with `400 invalid_parameter`: there is no
way to send the source's own query language.

```bash
curl 'https://api.example.org/v1/search?q=henri+matisse&facet=type&page=1&page_size=20'
```

## Records and formats

- `GET /v1/records/{id}`: one record; identifiers with `/`, `%` or
  Unicode (ARK, Handle) are encoded in the path.
- `format=csv` (with the `csv` capability) or `format=jsonld` on a
  search; `Accept: application/ld+json` on a record.
- `GET /v1/manifest/{id}`: a redirection to the record's IIIF manifest,
  when the institution publishes one.

## Other routes

- `GET /v1/facets`: counts only.
- `GET /v1/collections`: the published collections.
- `GET /v1/schema`: the public fields and what each may be used for.
- `GET /v1/suggest`: completion over a title field.
- `GET /v1/livez` and `GET /v1/readyz`: health.

## OAI-PMH

When the institution enables it, `GET /v1/oai` is an OAI-PMH 2.0
repository: Dublin Core (`oai_dc`), the six verbs, `from` and `until`,
signed resumption tokens valid 24 hours. On Silene's own copy, sets are
the published collections and deleted records stay listed as deleted.
It needs the `oai` capability.

## Errors, quotas and caching

Every error has the same shape and a stable code, listed in the
[error catalogue](errors.md):

```json
{"error": {"code": "not_found", "message": "…", "details": {}, "request_id": "…"}}
```

- `429`: too many requests; `Retry-After` says when to come back.
  `quota_exceeded`: the quota of the period is spent;
  `concurrency_exceeded`: two requests of the same caller (key or
  address) are already running: wait for them to finish.
- `503`: unavailable for now (source unreachable, publication suspended
  or rebuilding); it always carries `Retry-After`.
- Answers carry an `ETag`: send it back in `If-None-Match` and get a
  `304` when nothing changed. Public answers may be cached by shared
  caches; answers to a key are `private`.

## Stability

Silene never exposes the source's own query language, never returns a
field the institution did not approve for that use, and never answers a
request outside the published scope. A record that becomes private
disappears from every surface, OAI-PMH included.
