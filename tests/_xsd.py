"""Offline OAI-PMH XSD validator shared by unit and integration tests."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import xmlschema

_XSD = Path(__file__).resolve().parent / "fixtures" / "xsd"


@lru_cache(maxsize=1)
def oai_schema() -> xmlschema.XMLSchema:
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


def xsd_errors(document: str) -> list[str]:
    resource = xmlschema.XMLResource(document)
    return [
        str(e.reason or e) for e in oai_schema().iter_errors(resource, use_location_hints=False)
    ]
