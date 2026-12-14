"""OAI-PMH responses validated against the official XSDs (phase 2, R2.9).

The schemas in ``tests/fixtures/xsd`` are unmodified copies of the
OAI-PMH 2.0, oai_dc, oai-identifier, simple Dublin Core and xml.xsd
documents; they are loaded offline (``allow="sandbox"``). Every verb and
every error code the provider can emit is covered, with record content
chosen to stress escaping (XML-illegal characters, Unicode, markup).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
import xmlschema
from fastapi.testclient import TestClient

from app.dependencies import container

_XSD = Path(__file__).resolve().parents[1] / "fixtures" / "xsd"
_OAI = "{http://www.openarchives.org/OAI/2.0/}"
PAGE = 3


@pytest.fixture(scope="module")
def schema() -> xmlschema.XMLSchema:
    return xmlschema.XMLSchema(
        str(_XSD / "OAI-PMH.xsd"),
        locations={
            "http://www.openarchives.org/OAI/2.0/oai_dc/": str(_XSD / "oai_dc.xsd"),
            "http://www.openarchives.org/OAI/2.0/oai-identifier": str(_XSD / "oai-identifier.xsd"),
            "http://purl.org/dc/elements/1.1/": str(_XSD / "simpledc20021212.xsd"),
            "http://www.w3.org/XML/1998/namespace": str(_XSD / "xml.xsd"),
        },
        allow="sandbox",
    )


@pytest.fixture
def oai(client: TestClient) -> Any:
    cfg = container.config_manager.config
    cfg.oai.enabled = True
    cfg.oai.datestamp_field = "modified"
    cfg.oai.repository_identifier = "collections.example.org"
    cfg.oai.admin_email = "oai@example.org"
    cfg.oai.repository_name = "Musée & Archives <test>"
    cfg.auth.public_mode = "anonymous_allowed"
    container.policy.profile.page_size_max = PAGE
    adapter = container.adapter
    adapter.oai_docs = [
        {
            "id": f"ark:/12148/é {i}#",
            "type": "object",
            "title": f"Titre\x01 n°{i} <b>&amp;</b> ￾",
            "description": "Ligne 1\nLigne 2",
            "modified": f"2024-0{1 + i % 9}-01T10:00:00+02:00",
        }
        for i in range(PAGE + 2)
    ]
    adapter.get_record = lambda rid: {  # type: ignore[method-assign]
        "id": rid,
        "type": "object",
        "title": "Seul & unique",
        "modified": "2023-12-31T23:59:59Z",
    }
    return adapter


def _valid(schema: xmlschema.XMLSchema, client: TestClient, **params: str) -> ET.Element:
    response = client.get("/v1/oai", params=params)
    assert response.status_code == 200, response.text
    errors = [
        str(e.reason or e)
        for e in schema.iter_errors(xmlschema.XMLResource(response.text), use_location_hints=False)
    ]
    assert errors == [], f"{params}: {errors[:3]}\n{response.text[:800]}"
    return ET.fromstring(response.text)


def _code(root: ET.Element) -> str | None:
    err = root.find(f"{_OAI}error")
    return None if err is None else err.get("code")


def test_identify_is_valid(schema: xmlschema.XMLSchema, client: TestClient, oai: Any) -> None:
    root = _valid(schema, client, verb="Identify")
    assert _code(root) is None


def test_list_metadata_formats_is_valid(
    schema: xmlschema.XMLSchema, client: TestClient, oai: Any
) -> None:
    assert _code(_valid(schema, client, verb="ListMetadataFormats")) is None


def test_list_sets_is_valid(schema: xmlschema.XMLSchema, client: TestClient, oai: Any) -> None:
    assert _code(_valid(schema, client, verb="ListSets")) == "noSetHierarchy"


@pytest.mark.parametrize("verb", ["ListIdentifiers", "ListRecords"])
def test_every_page_of_a_list_is_valid(
    schema: xmlschema.XMLSchema, client: TestClient, oai: Any, verb: str
) -> None:
    root = _valid(schema, client, verb=verb, metadataPrefix="oai_dc")
    pages = 1
    token = root.find(f"{_OAI}{verb}/{_OAI}resumptionToken")
    while token is not None and token.text:
        root = _valid(schema, client, verb=verb, resumptionToken=token.text)
        pages += 1
        token = root.find(f"{_OAI}{verb}/{_OAI}resumptionToken")
    assert pages == 2 and token is not None  # final page: empty token element


def test_get_record_is_valid(schema: xmlschema.XMLSchema, client: TestClient, oai: Any) -> None:
    root = _valid(
        schema,
        client,
        verb="GetRecord",
        metadataPrefix="oai_dc",
        identifier="oai:collections.example.org:a%20b",
    )
    assert _code(root) is None


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"verb": "Nope"}, "badVerb"),
        ({}, "badVerb"),
        ({"verb": "ListRecords"}, "badArgument"),
        ({"verb": "ListRecords", "metadataPrefix": "oai_dc", "from": "2024-13-01"}, "badArgument"),
        ({"verb": "ListRecords", "resumptionToken": "v1.forged.token"}, "badResumptionToken"),
        ({"verb": "ListRecords", "metadataPrefix": "marc21"}, "cannotDisseminateFormat"),
        ({"verb": "GetRecord", "metadataPrefix": "oai_dc", "identifier": "x"}, "idDoesNotExist"),
        (
            {"verb": "ListIdentifiers", "metadataPrefix": "oai_dc", "from": "2030-01-01"},
            "noRecordsMatch",
        ),
        ({"verb": "ListRecords", "metadataPrefix": "oai_dc", "set": "a"}, "noSetHierarchy"),
    ],
)
def test_every_error_is_valid(
    schema: xmlschema.XMLSchema,
    client: TestClient,
    oai: Any,
    params: dict[str, str],
    code: str,
) -> None:
    assert _code(_valid(schema, client, **params)) == code


_ENVELOPE = (
    '<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
    "<responseDate>2024-01-01T00:00:00Z</responseDate>"
    '<request verb="{verb}">http://x/oai</request>{body}</OAI-PMH>'
)
_ID_DESC = (
    '<description><oai-identifier xmlns="http://www.openarchives.org/OAI/2.0/oai-identifier">'
    "<scheme>oai</scheme><repositoryIdentifier>{repo}</repositoryIdentifier>"
    "<delimiter>:</delimiter><sampleIdentifier>oai:{repo}:1</sampleIdentifier>"
    "</oai-identifier></description>"
)


@pytest.mark.parametrize(
    ("verb", "body"),
    [
        # Phase-1 defects the validator must catch (negative controls):
        ("ListRecords", "<ListRecords></ListRecords>"),  # empty list page
        (
            "Identify",
            "<Identify><repositoryName>r</repositoryName><baseURL>http://x/oai</baseURL>"
            "<protocolVersion>2.0</protocolVersion><adminEmail>a@b.org</adminEmail>"
            "<earliestDatestamp>1970-01-01T00:00:00Z</earliestDatestamp>"
            "<deletedRecord>no</deletedRecord><granularity>YYYY-MM-DDThh:mm:ssZ</granularity>"
            + _ID_DESC.format(repo="egg-api")  # not a domain-like repositoryIdentifier
            + "</Identify>",
        ),
    ],
)
def test_validator_rejects_known_defects(schema: xmlschema.XMLSchema, verb: str, body: str) -> None:
    document = _ENVELOPE.format(verb=verb, body=body)
    assert list(schema.iter_errors(xmlschema.XMLResource(document), use_location_hints=False))
