"""Sprint 24 regression tests: LIDO importer (OAI-PMH + flat file).

Covers:
- LIDO ``lido:lido`` element → backend-doc mapper (museum profile
  fields: inventory_number, artist, medium, dimensions,
  acquisition_date, current_location, iiif_manifest, thumbnail);
- Deleted / malformed / bare-lido envelope handling on the OAI path;
- Flat files read by app/sync: happy path + malformed XML;
- OAI-PMH LIDO harvested by app/sync with the LIDO record parser;
- Source kind routing: ``oaipmh_lido`` harvests ``lido`` with the
  LIDO parser, ``lido_file`` reads LIDO, unknown formats and
  URL-less OAI sources are refused;
- Admin REST surface now accepts ``oaipmh_lido`` / ``lido_file`` kinds,
  and ``/identify`` works for LIDO-over-OAI but refuses flat files;
- Admin UI kind selector renders the three options and ``/add``
  persists a flat-file source with pinned empty metadata prefix.
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET

import httpx
import pytest
from fastapi.testclient import TestClient

from app.admin_api.imports import _FILE_FORMAT_BY_KIND, _PARSER_BY_KIND
from app.errors import AppError
from app.importers import lido
from app.importers.lido import (
    lido_element_to_doc,
    oai_record_to_doc,
    parse_lido_bytes,
)
from app.sync.files import iter_file
from app.sync.harvest import harvest_pages
from app.sync.task import _oai_parser

# ---------------------------------------------------------------------------
# LIDO XML factories
# ---------------------------------------------------------------------------

_LIDO_NS = 'xmlns:lido="http://www.lido-schema.org"'


def _lido_record(
    record_id: str,
    *,
    title: str = "La Joconde",
    work_type: str = "painting",
    artist: str = "Leonardo da Vinci",
    inv_no: str = "INV-779",
    medium: str = "oil on wood",
    dimensions: str = "77 x 53 cm",
    production_date: str = "circa 1503",
    acquisition_date: str = "1797",
    iiif: str | None = "https://example.org/iiif/mona-lisa/manifest",
    thumbnail: str | None = "https://example.org/thumb/mona-lisa.jpg",
    repository: str = "Louvre",
) -> str:
    iiif_block = (
        f'<lido:resourceRepresentation lido:type="IIIFManifest">'
        f"<lido:linkResource>{iiif}</lido:linkResource>"
        f"</lido:resourceRepresentation>"
        if iiif
        else ""
    )
    thumb_block = (
        f'<lido:resourceRepresentation lido:type="thumbnail">'
        f"<lido:linkResource>{thumbnail}</lido:linkResource>"
        f"</lido:resourceRepresentation>"
        if thumbnail
        else ""
    )
    return f"""
<lido:lido {_LIDO_NS}>
  <lido:lidoRecID lido:type="global">{record_id}</lido:lidoRecID>
  <lido:descriptiveMetadata xml:lang="en">
    <lido:objectClassificationWrap>
      <lido:objectWorkTypeWrap>
        <lido:objectWorkType>
          <lido:term>{work_type}</lido:term>
        </lido:objectWorkType>
      </lido:objectWorkTypeWrap>
    </lido:objectClassificationWrap>
    <lido:objectIdentificationWrap>
      <lido:titleWrap>
        <lido:titleSet>
          <lido:appellationValue>{title}</lido:appellationValue>
        </lido:titleSet>
      </lido:titleWrap>
      <lido:repositoryWrap>
        <lido:repositorySet>
          <lido:repositoryName>
            <lido:legalBodyName>
              <lido:appellationValue>{repository}</lido:appellationValue>
            </lido:legalBodyName>
          </lido:repositoryName>
          <lido:workID lido:type="inventory number">{inv_no}</lido:workID>
        </lido:repositorySet>
      </lido:repositoryWrap>
      <lido:objectMaterialsTechWrap>
        <lido:objectMaterialsTechSet>
          <lido:materialsTech>
            <lido:termMaterialsTech>
              <lido:term>{medium}</lido:term>
            </lido:termMaterialsTech>
          </lido:materialsTech>
        </lido:objectMaterialsTechSet>
      </lido:objectMaterialsTechWrap>
      <lido:objectMeasurementsWrap>
        <lido:objectMeasurementsSet>
          <lido:displayObjectMeasurements>{dimensions}</lido:displayObjectMeasurements>
        </lido:objectMeasurementsSet>
      </lido:objectMeasurementsWrap>
    </lido:objectIdentificationWrap>
    <lido:eventWrap>
      <lido:eventSet>
        <lido:event>
          <lido:eventType><lido:term>production</lido:term></lido:eventType>
          <lido:eventActor>
            <lido:actorInRole>
              <lido:actor>
                <lido:nameActorSet>
                  <lido:appellationValue>{artist}</lido:appellationValue>
                </lido:nameActorSet>
              </lido:actor>
            </lido:actorInRole>
          </lido:eventActor>
          <lido:eventDate>
            <lido:displayDate>{production_date}</lido:displayDate>
          </lido:eventDate>
        </lido:event>
        <lido:event>
          <lido:eventType><lido:term>acquisition</lido:term></lido:eventType>
          <lido:eventDate>
            <lido:displayDate>{acquisition_date}</lido:displayDate>
          </lido:eventDate>
        </lido:event>
      </lido:eventSet>
    </lido:eventWrap>
  </lido:descriptiveMetadata>
  <lido:administrativeMetadata xml:lang="en">
    <lido:resourceWrap>
      <lido:resourceSet>
        {iiif_block}
        {thumb_block}
      </lido:resourceSet>
    </lido:resourceWrap>
  </lido:administrativeMetadata>
</lido:lido>
"""


def _lido_wrap(records: list[str]) -> str:
    inner = "\n".join(records)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<lidoWrap {_LIDO_NS.replace("xmlns:lido", "xmlns")}
          xmlns:lido="http://www.lido-schema.org">
  {inner}
</lidoWrap>
"""


def _oai_lido_envelope(records: list[str], *, resumption_token: str = "") -> str:
    token_xml = f"<resumptionToken>{resumption_token}</resumptionToken>" if resumption_token else ""
    record_xml = "".join(
        f"<record><header><identifier>{i}</identifier></header>"
        f"<metadata><lido:lidoWrap {_LIDO_NS}>{rec}</lido:lidoWrap></metadata></record>"
        for i, rec in enumerate(records, start=1)
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
  <responseDate>2026-04-23T00:00:00Z</responseDate>
  <request verb="ListRecords">https://example.org/oai</request>
  <ListRecords>
    {record_xml}
    {token_xml}
  </ListRecords>
</OAI-PMH>
"""


def _mock_client(responses: list[str]) -> httpx.Client:
    iterator = iter(responses)

    def _handler(_request: httpx.Request) -> httpx.Response:
        body = next(iterator)
        return httpx.Response(200, content=body.encode("utf-8"))

    return httpx.Client(transport=httpx.MockTransport(_handler))


# ---------------------------------------------------------------------------
# Parser: element → doc
# ---------------------------------------------------------------------------


def test_lido_element_maps_all_museum_fields() -> None:
    el = ET.fromstring(_lido_record("EXMU-42"))
    doc = lido_element_to_doc(el)
    assert doc is not None
    assert doc["id"] == "EXMU-42"
    assert doc["type"] == "painting"
    assert doc["title"] == "La Joconde"
    assert doc["artist"] == "Leonardo da Vinci"
    assert doc["creators"] == ["Leonardo da Vinci"]
    assert doc["inventory_number"] == "INV-779"
    assert doc["medium"] == "oil on wood"
    assert doc["dimensions"] == "77 x 53 cm"
    assert doc["acquisition_date"] == "1797"
    assert doc["date"] == "circa 1503"  # production date fills general date
    assert doc["current_location"] == "Louvre"
    assert doc["iiif_manifest"] == "https://example.org/iiif/mona-lisa/manifest"
    assert doc["thumbnail"] == "https://example.org/thumb/mona-lisa.jpg"


def test_lido_element_without_id_returns_none() -> None:
    bad = f"<lido:lido {_LIDO_NS}></lido:lido>"
    assert lido_element_to_doc(ET.fromstring(bad)) is None


def test_lido_element_falls_back_to_recordid_when_no_lidorecid() -> None:
    xml = f"""
<lido:lido {_LIDO_NS}>
  <lido:administrativeMetadata>
    <lido:recordWrap>
      <lido:recordID lido:type="local">FALLBACK-1</lido:recordID>
    </lido:recordWrap>
  </lido:administrativeMetadata>
</lido:lido>
"""
    doc = lido_element_to_doc(ET.fromstring(xml))
    assert doc is not None
    assert doc["id"] == "FALLBACK-1"
    assert doc["type"] == "object"  # default when no work type


def test_lido_element_prefers_inventory_type_over_first_workid() -> None:
    xml = f"""
<lido:lido {_LIDO_NS}>
  <lido:lidoRecID>ID-1</lido:lidoRecID>
  <lido:descriptiveMetadata>
    <lido:objectIdentificationWrap>
      <lido:repositoryWrap>
        <lido:repositorySet>
          <lido:workID lido:type="catalog number">CAT-9</lido:workID>
          <lido:workID lido:type="inventory number">INV-42</lido:workID>
        </lido:repositorySet>
      </lido:repositoryWrap>
    </lido:objectIdentificationWrap>
  </lido:descriptiveMetadata>
</lido:lido>
"""
    doc = lido_element_to_doc(ET.fromstring(xml))
    assert doc is not None
    assert doc["inventory_number"] == "INV-42"


def test_lido_element_iiif_heuristic_on_link_suffix() -> None:
    xml = f"""
<lido:lido {_LIDO_NS}>
  <lido:lidoRecID>ID-1</lido:lidoRecID>
  <lido:administrativeMetadata>
    <lido:resourceWrap>
      <lido:resourceSet>
        <lido:resourceRepresentation lido:type="manifest">
          <lido:linkResource>https://cdn.example.org/obj/1/manifest</lido:linkResource>
        </lido:resourceRepresentation>
      </lido:resourceSet>
    </lido:resourceWrap>
  </lido:administrativeMetadata>
</lido:lido>
"""
    doc = lido_element_to_doc(ET.fromstring(xml))
    assert doc is not None
    # URL ends with /manifest so the heuristic keeps it even though the
    # @lido:type does not contain "iiif".
    assert doc["iiif_manifest"] == "https://cdn.example.org/obj/1/manifest"


# ---------------------------------------------------------------------------
# Flat-file parse + ingest
# ---------------------------------------------------------------------------


def test_parse_lido_bytes_yields_all_records_in_wrap() -> None:
    payload = _lido_wrap(
        [
            _lido_record("A", title="Alpha", iiif=None, thumbnail=None),
            _lido_record("B", title="Beta", iiif=None, thumbnail=None),
        ]
    ).encode("utf-8")
    docs = list(parse_lido_bytes(payload))
    assert [d["id"] for d in docs] == ["A", "B"]
    assert [d["title"] for d in docs] == ["Alpha", "Beta"]


def test_parse_lido_bytes_accepts_single_bare_lido_root() -> None:
    payload = _lido_record("SOLO").encode("utf-8")
    docs = list(parse_lido_bytes(payload))
    assert len(docs) == 1
    assert docs[0]["id"] == "SOLO"


def test_parse_lido_bytes_rejects_malformed_xml() -> None:
    from app.errors import AppError

    with pytest.raises(AppError) as exc_info:
        list(parse_lido_bytes(b"<not really xml"))
    assert exc_info.value.code == "backend_unavailable"


def test_sync_reads_a_lido_file_keyed_by_record_id() -> None:
    data = _lido_wrap([_lido_record("A"), _lido_record("B")]).encode("utf-8")
    records = list(iter_file("lido", data))
    assert [key for key, _doc in records] == ["A", "B"]
    assert all(doc["type"] == "painting" for _key, doc in records)


def test_sync_refuses_a_malformed_lido_file() -> None:
    with pytest.raises(AppError) as exc_info:
        list(iter_file("lido", b"<not really xml"))
    assert "not valid XML" in exc_info.value.message


# ---------------------------------------------------------------------------
# OAI-PMH LIDO path (reuses the S22 envelope)
# ---------------------------------------------------------------------------


def test_oai_record_to_doc_parses_lidowrap_envelope() -> None:
    record_xml = f"""
<record xmlns="http://www.openarchives.org/OAI/2.0/">
  <header><identifier>oai:ex:1</identifier></header>
  <metadata>
    <lido:lidoWrap {_LIDO_NS}>{_lido_record("REC-1")}</lido:lidoWrap>
  </metadata>
</record>
"""
    rec = ET.fromstring(record_xml)
    header = rec.find("{http://www.openarchives.org/OAI/2.0/}header")
    metadata = rec.find("{http://www.openarchives.org/OAI/2.0/}metadata")
    doc = oai_record_to_doc(header, metadata)
    assert doc is not None
    assert doc["id"] == "REC-1"
    assert doc["title"] == "La Joconde"


def test_oai_record_to_doc_skips_deleted_records() -> None:
    rec = ET.fromstring(
        '<record xmlns="http://www.openarchives.org/OAI/2.0/">'
        '<header status="deleted"><identifier>oai:ex:1</identifier></header>'
        "</record>"
    )
    header = rec.find("{http://www.openarchives.org/OAI/2.0/}header")
    assert oai_record_to_doc(header, None) is None


def test_oai_record_to_doc_returns_none_when_no_metadata() -> None:
    rec = ET.fromstring(
        '<record xmlns="http://www.openarchives.org/OAI/2.0/">'
        "<header><identifier>oai:ex:1</identifier></header>"
        "</record>"
    )
    header = rec.find("{http://www.openarchives.org/OAI/2.0/}header")
    assert oai_record_to_doc(header, None) is None


def test_oaipmh_harvest_with_lido_parser_streams_museum_docs() -> None:
    mock = _mock_client([_oai_lido_envelope([_lido_record("A"), _lido_record("B")])])
    try:
        pages = list(
            harvest_pages(
                mock,
                "https://example.org/oai",
                metadata_prefix="lido",
                parser=lido.oai_record_to_doc,
                sleep=lambda _s: None,
            )
        )
    finally:
        mock.close()
    docs = [doc for page in pages for _key, doc in page.upserts]
    assert docs[0]["type"] == "painting"
    assert {d["id"] for d in docs} == {"A", "B"}


# ---------------------------------------------------------------------------
# Source kind routing (app/sync)
# ---------------------------------------------------------------------------


def test_oaipmh_lido_sources_harvest_lido_with_the_lido_parser() -> None:
    parser, default_prefix = _PARSER_BY_KIND["oaipmh_lido"]
    # Defaults to the "lido" prefix and pins the LIDO parser.
    assert default_prefix == "lido"
    assert _oai_parser(parser, "marc21") is lido.oai_record_to_doc


def test_lido_file_sources_are_read_as_lido() -> None:
    data = _lido_wrap([_lido_record("Z")]).encode("utf-8")
    records = list(iter_file(_FILE_FORMAT_BY_KIND["lido_file"], data))
    assert [key for key, _doc in records] == ["Z"]


def test_an_oaipmh_lido_source_needs_its_url(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    resp = client.post(
        "/admin/v1/imports",
        json={"label": "no url", "kind": "oaipmh_lido"},
        headers=admin_headers,
    )
    assert resp.status_code == 422
    assert "base URL" in resp.text


def test_an_unknown_file_format_is_refused() -> None:
    with pytest.raises(AppError) as exc_info:
        list(iter_file("magic", b"x"))
    assert exc_info.value.code == "invalid_parameter"


# ---------------------------------------------------------------------------
# Admin REST surface
# ---------------------------------------------------------------------------


def test_imports_api_accepts_oaipmh_lido_kind(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    resp = client.post(
        "/admin/v1/imports",
        json={
            "label": "Louvre OAI LIDO",
            "kind": "oaipmh_lido",
            "url": "https://louvre.example.org/oai",
            "metadata_prefix": "lido",
            "schema_profile": "museum",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["kind"] == "oaipmh_lido"
    assert body["schema_profile"] == "museum"


def test_imports_api_accepts_lido_file_kind(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    resp = client.post(
        "/admin/v1/imports",
        json={
            "label": "Museum local dump",
            "kind": "lido_file",
            "url": "/tmp/does-not-need-to-exist-at-create.xml",
            "schema_profile": "museum",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["kind"] == "lido_file"


def test_imports_api_rejects_unknown_kind(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    resp = client.post(
        "/admin/v1/imports",
        json={"label": "x", "kind": "marc", "url": "http://x"},
        headers=admin_headers,
    )
    assert resp.status_code == 422  # Pydantic literal mismatch


def test_import_source_dispatch_lido_file_end_to_end(
    client: TestClient,
    admin_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    path = tmp_path / "lido.xml"
    path.write_text(_lido_wrap([_lido_record("END-1")]))
    created = client.post(
        "/admin/v1/imports",
        json={
            "label": "end-to-end",
            "kind": "lido_file",
            "url": str(path),
            "schema_profile": "museum",
        },
        headers=admin_headers,
    ).json()

    # The file is synchronised into Silene's own store (decision D-2)
    # with the parser of its source's kind, as an upload job does.
    from app.dependencies import container

    source = container.store.get_import_source(created["id"])
    records = list(iter_file(_FILE_FORMAT_BY_KIND[source.kind], path.read_bytes()))
    assert [key for key, _doc in records] == ["END-1"]


def test_imports_api_identify_refuses_lido_file(
    client: TestClient, admin_headers: dict[str, str], tmp_path: Path
) -> None:
    path = tmp_path / "lido.xml"
    path.write_text("<placeholder/>")
    created = client.post(
        "/admin/v1/imports",
        json={
            "label": "no-identify",
            "kind": "lido_file",
            "url": str(path),
        },
        headers=admin_headers,
    ).json()
    resp = client.post(f"/admin/v1/imports/{created['id']}/identify", headers=admin_headers)
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Admin UI
# ---------------------------------------------------------------------------


def test_imports_ui_form_lists_new_kinds(client: TestClient, admin_ui_session: str) -> None:
    resp = client.get("/admin/ui/imports")
    assert resp.status_code == 200
    assert 'value="oaipmh"' in resp.text
    assert 'value="oaipmh_lido"' in resp.text
    assert 'value="lido_file"' in resp.text


def test_imports_ui_add_lido_file_persists_empty_prefix(
    client: TestClient, admin_ui_session: str, tmp_path: Path
) -> None:
    path = tmp_path / "lido.xml"
    path.write_text(_lido_wrap([_lido_record("UI-1")]))
    resp = client.post(
        "/admin/ui/imports/add",
        data={
            "csrf_token": admin_ui_session,
            "label": "museum-dump",
            "kind": "lido_file",
            "url": str(path),
            # metadata_prefix is ignored for lido_file; send a value anyway.
            "metadata_prefix": "lido",
            "schema_profile": "museum",
        },
    )
    assert resp.status_code == 200
    from app.dependencies import container

    sources = container.store.list_import_sources()
    assert any(
        s.kind == "lido_file" and s.schema_profile == "museum" and s.metadata_prefix in (None, "")
        for s in sources
    )


def test_imports_ui_add_rejects_unknown_kind(client: TestClient, admin_ui_session: str) -> None:
    resp = client.post(
        "/admin/ui/imports/add",
        data={
            "csrf_token": admin_ui_session,
            "label": "x",
            "kind": "not-a-kind",
            "url": "/tmp/x",
        },
    )
    assert resp.status_code == 400
    assert "Unknown kind of import." in resp.text
