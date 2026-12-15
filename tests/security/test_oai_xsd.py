"""OAI-PMH responses validated against the official XSDs (phase 2, R2.9).

The schemas in ``tests/fixtures/xsd`` are unmodified copies of the
OAI-PMH 2.0, oai_dc, oai-identifier, simple Dublin Core and xml.xsd
documents; they are loaded offline (``allow="sandbox"``). Every verb and
every error code the provider can emit is covered, with record content
chosen to stress escaping (XML-illegal characters, Unicode, markup).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

import pytest
import xmlschema
from fastapi.testclient import TestClient

from app.dependencies import container
from tests._xsd import oai_schema, xsd_errors

_OAI = "{http://www.openarchives.org/OAI/2.0/}"
PAGE = 3


@pytest.fixture(scope="module")
def schema() -> xmlschema.XMLSchema:
    return oai_schema()


@pytest.fixture
def oai(client: TestClient) -> Any:
    cfg = container.config_manager.config
    cfg.oai.enabled = True
    cfg.publication.anonymous_capabilities = ["search", "oai"]
    cfg.oai.datestamp_field = "modified"
    cfg.oai.repository_identifier = "collections.example.org"
    cfg.oai.admin_email = "oai@example.org"
    cfg.oai.direct_completeness_acknowledged = True
    cfg.oai.repository_name = "Musée & Archives <test>"
    cfg.publication.status = "public"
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
    adapter.get_record = lambda rid, _scope=None: {  # type: ignore[method-assign]
        "id": rid,
        "type": "object",
        "title": "Seul & unique",
        "modified": "2023-12-31T23:59:59Z",
    }
    return adapter


def _valid(schema: xmlschema.XMLSchema, client: TestClient, **params: str) -> ET.Element:
    response = client.get("/v1/oai", params=params)
    assert response.status_code == 200, response.text
    errors = xsd_errors(response.text)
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
            + _ID_DESC.format(repo="silene")  # not a domain-like repositoryIdentifier
            + "</Identify>",
        ),
    ],
)
def test_validator_rejects_known_defects(schema: xmlschema.XMLSchema, verb: str, body: str) -> None:
    document = _ENVELOPE.format(verb=verb, body=body)
    assert list(schema.iter_errors(xmlschema.XMLResource(document), use_location_hints=False))


# Review finding 12: malformed values are a badArgument, never echoed.
@pytest.mark.parametrize(
    "params",
    [
        {"verb": "ListRecords", "metadataPrefix": "oai_dc", "set": "a b"},
        {"verb": "ListIdentifiers", "metadataPrefix": "oai_dc", "set": "x", "from": "2024-13-45"},
        {"verb": "ListIdentifiers", "metadataPrefix": "oai dc"},
        {"verb": "GetRecord", "metadataPrefix": "<x>", "identifier": "oai:x:1"},
        {"verb": "ListRecords", "metadataPrefix": "oai_dc", "until": "yesterday"},
    ],
)
def test_review_12_malformed_arguments_are_valid_bad_argument(
    schema: xmlschema.XMLSchema, client: TestClient, oai: Any, params: dict[str, str]
) -> None:
    root = _valid(schema, client, **params)
    assert _code(root) == "badArgument"
    request = root.find(f"{_OAI}request")
    assert request is not None and request.attrib == {}


def test_review_12_well_formed_set_is_no_set_hierarchy(
    schema: xmlschema.XMLSchema, client: TestClient, oai: Any
) -> None:
    root = _valid(schema, client, verb="ListRecords", metadataPrefix="oai_dc", set="a:b")
    assert _code(root) == "noSetHierarchy"


def test_review_12_list_metadata_formats_for_an_unknown_item(
    schema: xmlschema.XMLSchema, client: TestClient, oai: Any
) -> None:
    oai.get_record = lambda rid, _scope=None: None
    known = "oai:collections.example.org:ark%3A%2F1"
    root = _valid(schema, client, verb="ListMetadataFormats", identifier=known)
    assert _code(root) == "idDoesNotExist"
    root = _valid(schema, client, verb="ListMetadataFormats", identifier="oai:elsewhere.org:1")
    assert _code(root) == "idDoesNotExist"


def test_review_12_list_metadata_formats_for_a_known_item(
    schema: xmlschema.XMLSchema, client: TestClient, oai: Any
) -> None:
    known = "oai:collections.example.org:rec-1"
    root = _valid(schema, client, verb="ListMetadataFormats", identifier=known)
    assert _code(root) is None


def test_review_16_public_address_wins_over_the_host_header(
    schema: xmlschema.XMLSchema, client: TestClient, oai: Any
) -> None:
    # Decision I-16: the baseURL comes from network.public_base_url only.
    from app.config.models import NetworkConfig

    container.config_manager.config.network = NetworkConfig(
        public_base_url="http://oai.example.org", allowed_hosts=["testserver"]
    )
    root = _valid(schema, client, verb="Identify")
    assert root.findtext(f".//{_OAI}baseURL") == "http://oai.example.org/v1/oai"
    assert root.findtext(f"{_OAI}request") == "http://oai.example.org/v1/oai"
    spoofed = client.get("/v1/oai", params={"verb": "Identify"}, headers={"Host": "evil.test"})
    assert spoofed.status_code == 400
    assert "evil.test" not in spoofed.text


def test_review_16_oai_base_url_is_refused_with_a_pointer() -> None:
    from pydantic import ValidationError

    from app.config.models import AppConfig, OaiConfig

    with pytest.raises(ValidationError, match=r"network\.public_base_url"):
        OaiConfig.model_validate({"base_url": "https://oai.example.org/v1/oai"})
    with pytest.raises(ValidationError, match=r"oai\.base_url was removed"):
        AppConfig.model_validate({"oai": {"base_url": "https://oai.example.org/v1/oai"}})
