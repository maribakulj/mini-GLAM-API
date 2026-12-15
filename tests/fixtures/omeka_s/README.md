# Omeka S fixtures

Anonymous responses of real Omeka S instances (4.2.1 and 4.1.1, from the
official archives, on PHP 8.3 and MariaDB), populated with the synthetic
dataset `silene-synthetic-v1` (CC0). Recorded by
`scripts/qualification/omeka_s/record_fixtures.py`; see
[scripts/qualification/README.md](../../../scripts/qualification/README.md).

**They qualify nothing** (decision D-5). They let unit tests run fast and
offline; a profile is qualified only by the `qualification.yml` workflow
against a live instance.

Each file is one response:

```json
{"url_path": "/api/items?page=1&per_page=5", "method": "GET", "status": 200,
 "headers": {"Content-Type": "...", "Omeka-S-Version": "...",
             "Omeka-S-Total-Results": "...", "Link": "..."},
 "body": [...]}
```

`body_text` replaces `body` when the answer is not JSON (`/api` answers
HTML). Item fixtures add `dataset_id` and `case`. `manifest.json` gives the
version, the base URL the bodies contain (`http://127.0.0.1:8421` or
`:8411`), the dataset fingerprint and the dataset id -> `o:id` maps.

List responses are filtered to the dataset's records (by
`dcterms:identifier`): nothing else from an instance enters the
repository. Timestamps (`o:created`, `o:modified`) are those of the
recording.

Two files contain a canary on purpose:

- `item_unapproved_field.json`: the public `dcterms:provenance` value is
  the non-approved field; Silene must not publish it.
- `item_private_first_title.json`: Omeka derives `o:title` from the first
  `dcterms:title` value even when that value is private, so the anonymous
  JSON shows the private title in `o:title` while `dcterms:title` lists
  only the public value. Silene must not read `o:title`.
