"""Offline OAI-PMH XSD validator shared by unit and integration tests."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import xmlschema
from xmlschema.exceptions import XMLSchemaKeyError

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


# ``xsi:type="prefix:name"``: a type named by a namespace prefix.
_XSI_TYPE = re.compile(r'\s+xsi:type="([A-Za-z_][\w.-]*):[^"]*"')


def _errors(document: str) -> list[str]:
    resource = xmlschema.XMLResource(document)
    return [
        str(e.reason or e) for e in oai_schema().iter_errors(resource, use_location_hints=False)
    ]


def xsd_errors(document: str) -> list[str]:
    """The schema errors of ``document``, every one reported.

    An ``xsi:type`` whose prefix the document never declares (AtoM 2.10.2
    writes ``dc:language xsi:type="dcterms:ISO639-3"`` without declaring
    ``dcterms``) stops the validator instead of being reported: it is
    reported as one error, and the rest of the document is still checked,
    without those attributes.
    """
    try:
        return _errors(document)
    except XMLSchemaKeyError:
        undeclared = sorted(
            {p for p in _XSI_TYPE.findall(document) if f"xmlns:{p}=" not in document}
        )
        if not undeclared:
            raise
        cleaned = _XSI_TYPE.sub(lambda m: "" if m.group(1) in undeclared else m.group(0), document)
        found = f"xsi:type with an undeclared namespace prefix: {', '.join(undeclared)}"
        return [found, *_errors(cleaned)]
