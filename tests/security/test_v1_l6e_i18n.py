"""Lot L6-e: French and English on every surface, the expert mode apart (spec V1 §5.1, §14; I-35).

Static guards, on the sources:

* no user-visible text in a template outside ``t()`` (text nodes, visible
  attributes, string literals a template prints);
* the French and English catalogues have the same keys, every key a
  template asks for exists, and no key is orphan;
* every error code that can reach the interface (an AST scan of ``app/``)
  has its ``errors.<code>`` entry in French and in English;
* ``index``, ``keyword``, ``DSL``, ``env var``, ``JSON`` and ``YAML`` are
  absent from the texts of the simple mode;
* French texts follow the codebase's typography (a space before ``:``).

On the running application (``TestClient``):

* every page renders in French and in English, the simple ones without
  the banned words, the expert ones labelled as such;
* an error is shown by its code, in the operator's language; a code
  missing from the catalogue gives a generic text with the code, never the
  English message alone; the English message appears in expert mode only;
* the API keeps its English messages and stable codes, whatever
  ``Accept-Language`` says;
* choosing the language in the assistant changes the active configuration
  only after a preview and an explicit confirmation;
* dates and numbers follow the language.
"""

from __future__ import annotations

import ast
import re
import string
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jinja2 import Environment

from app.admin_ui.messages import errors as error_messages
from app.admin_ui.modes import BANNED_SIMPLE_WORDS, EXPERT_PATHS, is_expert
from app.connectors.errors import CONNECTOR_ERROR_KINDS, allowed_codes
from app.dependencies import container
from app.errors import AppError
from app.i18n import EN, FR, LANG_COOKIE, translator
from app.l10n import format_date, format_number, format_size
from app.user_errors import (
    JOB_CODES,
    UNKNOWN_KEY,
    UiError,
    catalogue_key,
    error_text,
    ui_error,
)

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app"
TEMPLATE_DIRS = (APP / "admin_ui" / "templates", APP / "landing" / "templates")

# Key prefixes of the expert mode: the only texts allowed the technical words.
EXPERT_PREFIXES = (
    "expert.",
    "config.",
    "mapping.",
    "imports.",
    "usage.",
    "history.",
    "help.expert.",
)

SIMPLE_PAGES = (
    "/admin/ui",
    "/admin/ui/setup",
    "/admin/ui/setup/omeka",
    "/admin/ui/network",
    "/admin/ui/keys",
    "/admin/ui/maintenance",
    "/admin/ui/help",
)
EXPERT_PAGES = (
    "/admin/ui/config",
    "/admin/ui/config/history",
    "/admin/ui/mapping",
    "/admin/ui/imports",
    "/admin/ui/usage",
    "/admin/ui/help/expert",
    "/admin/ui/setup/backend",
)


def _templates() -> list[Path]:
    return sorted(p for d in TEMPLATE_DIRS for p in d.rglob("*.html"))


# ---------------------------------------------------------------------------
# Templates: no text outside t()
# ---------------------------------------------------------------------------

_HOLE = "\x00"
_VISIBLE_ATTRIBUTES = {"placeholder", "title", "aria-label", "alt", "aria-description"}
# A single token: an identifier, a path, a URL, an example value.
_TOKEN = re.compile(r"^[\w.:/@\-?=&#%~+,;*$\[\]<>]+$")
# A translation key, whole or the prefix of a key built in the template.
_KEY = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*\.?$")


class _Text(HTMLParser):
    """Text nodes and visible attributes of a template whose Jinja parts are holes."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"code", "script", "style"}:
            self._skip += 1
        for name, value in attrs:
            if name in _VISIBLE_ATTRIBUTES and value and not _allowed(value, attribute=True):
                self.found.append(f'{name}="{value}"')

    def handle_endtag(self, tag: str) -> None:
        if tag in {"code", "script", "style"} and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip and not _allowed(data, attribute=False):
            self.found.append(data.strip())


def _allowed(text: str, *, attribute: bool) -> bool:
    if attribute:
        bare = text.replace(_HOLE, " ").strip()
        return not re.search(r"[^\W\d_]", bare) or bool(_TOKEN.match(bare))
    # A version ("v" and the number) and a path ("/v1/search") are not words.
    words = re.sub("v" + _HOLE, _HOLE, text).replace(_HOLE, " ").split()
    return all(not re.search(r"[^\W\d_]", w) or w.startswith("/") for w in words)


def _template_problems(source: str) -> list[str]:
    """Visible text a template writes itself, and English its code prints."""
    env = Environment()
    html_parts: list[str] = []
    problems: list[str] = []
    in_output = False
    previous = ""
    for _, kind, value in env.lex(source):
        if kind == "data":
            html_parts.append(value)
            continue
        if kind in {"variable_begin", "block_begin"}:
            written = "".join(html_parts)
            # Printed inside a tag: an attribute value (a class, a hidden
            # value), checked by the HTML pass when it is a visible one.
            in_output = kind == "variable_begin" and written.rfind("<") <= written.rfind(">")
            html_parts.append(_HOLE)
        if kind == "string":
            literal = value[1:-1]
            letters = re.search(r"[^\W\d_]", literal) is not None
            spaced = letters and " " in literal.strip()
            capital = letters and literal[:1].isupper()
            printed = in_output and previous in {"or", "else"} and letters
            is_key = "." in literal and _KEY.match(literal) is not None
            if (spaced or capital or printed) and not is_key:
                problems.append(f"string {value}")
        if kind == "name" or kind == "string":
            previous = value
    parser = _Text()
    parser.feed("".join(html_parts))
    parser.close()
    return problems + [f"text {found!r}" for found in parser.found]


def test_the_guard_catches_text_outside_t() -> None:
    assert _template_problems("<p>Hello</p>")
    assert _template_problems('<input placeholder="My catalogue" />')
    assert _template_problems("{{ value or 'never' }}")
    assert _template_problems("{% set labels = {'a': '1. Backend'} %}")
    assert not _template_problems("<p>{{ t('a.b') }} — {{ n }}</p><code>/v1/search</code>")
    assert not _template_problems('<input placeholder="https://example.org:9200" />')


@pytest.mark.parametrize("path", _templates(), ids=lambda p: str(p.relative_to(APP)))
def test_no_template_text_outside_t(path: Path) -> None:
    problems = _template_problems(path.read_text(encoding="utf-8"))
    assert not problems, f"{path.relative_to(ROOT)}: " + "; ".join(problems)


# ---------------------------------------------------------------------------
# Catalogues: parity, keys asked for, no orphan
# ---------------------------------------------------------------------------


def test_french_and_english_have_the_same_keys() -> None:
    assert set(EN) == set(FR), sorted(set(EN) ^ set(FR))


def test_french_and_english_have_the_same_fields() -> None:
    def fields(text: str) -> set[str]:
        return {f for _, f, _, _ in string.Formatter().parse(text) if f}

    differ = [k for k in EN if fields(EN[k]) != fields(FR[k])]
    assert not differ, differ


def _template_strings() -> set[str]:
    env = Environment()
    found: set[str] = set()
    for path in _templates():
        for _, kind, value in env.lex(path.read_text(encoding="utf-8")):
            if kind == "string":
                found.add(value[1:-1])
    return found


def _code_strings() -> set[str]:
    found: set[str] = set()
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                found.add(node.value)
    return found


def test_every_key_a_template_asks_for_exists() -> None:
    literals = {s for s in _template_strings() if _KEY.match(s) and "." in s}
    missing = sorted(
        s
        for s in literals
        if s.split(".")[0] in {k.split(".")[0] for k in EN}
        and not (s in EN or (s.endswith(".") and any(k.startswith(s) for k in EN)))
        and not any(k.startswith(s + ".") for k in EN)
    )
    assert not missing, missing


def test_no_key_is_orphan() -> None:
    catalogues = {APP / "i18n.py", *APP.rglob("messages.py"), *APP.rglob("messages/*.py")}
    used: set[str] = _template_strings()
    for path in APP.rglob("*.py"):
        if path in catalogues:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                used.add(node.value)
    prefixes = tuple(u for u in used if u.endswith(".") and _KEY.match(u))
    orphans = sorted(k for k in EN if k not in used and not k.startswith(prefixes))
    assert not orphans, orphans


def test_french_typography_follows_the_codebase() -> None:
    # A space before ":" (the codebase's convention), outside URLs, times
    # and code-like tokens ("hôte:port", "photos:collection42").
    bad = [
        k
        for k, v in FR.items()
        if re.search(r"[^\W\d_][»)]?:(\s|$)", v) and not re.search(r"https?:", v)
    ]
    assert not bad, bad
    no_space = [k for k, v in FR.items() if re.search(r"\w[;!?](\s|$)", v)]
    assert not no_space, no_space


# ---------------------------------------------------------------------------
# Error codes: an entry for each, in both languages
# ---------------------------------------------------------------------------


def _is_app_error_subclass(node: ast.ClassDef) -> bool:
    return any(isinstance(b, ast.Name) and b.id == "AppError" for b in node.bases)


def _scan_codes() -> tuple[set[str], set[str]]:
    """Codes written in ``app/``, and the call sites whose code is not a literal."""
    codes: set[str] = set()
    dynamic: set[str] = set()
    for path in APP.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        where = str(path.relative_to(ROOT))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and _is_app_error_subclass(node):
                for inner in ast.walk(node):
                    if (
                        isinstance(inner, ast.Call)
                        and isinstance(inner.func, ast.Attribute)
                        and inner.func.attr == "__init__"
                        and inner.args
                        and isinstance(inner.args[0], ast.Constant)
                    ):
                        codes.add(str(inner.args[0].value))
            if isinstance(node, ast.Call):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
                if name == "AppError":
                    arg = node.args[0] if node.args else None
                    for kw in node.keywords:
                        if kw.arg == "code":
                            arg = kw.value
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        codes.add(arg.value)
                    else:
                        dynamic.add(f"{where}:{ast.unparse(arg) if arg else None}")
                for kw in node.keywords:
                    if (
                        kw.arg
                        and kw.arg.endswith("code")
                        and isinstance(kw.value, ast.Constant)
                        and isinstance(kw.value.value, str)
                    ):
                        codes.add(kw.value.value)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                args = node.args.args + node.args.kwonlyargs
                defaults = [*node.args.defaults, *node.args.kw_defaults]
                for arg, default in zip(args[len(args) - len(defaults) :], defaults, strict=True):
                    if (
                        arg.arg.endswith("code")
                        and isinstance(default, ast.Constant)
                        and isinstance(default.value, str)
                    ):
                        codes.add(default.value)
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values, strict=True):
                    if (
                        isinstance(key, ast.Constant)
                        and key.value == "code"
                        and isinstance(value, ast.Constant)
                        and isinstance(value.value, str)
                    ):
                        codes.add(value.value)
    for kind in CONNECTOR_ERROR_KINDS:
        codes.update(allowed_codes(kind))
    # Silene's codes are snake_case; OAI-PMH's (badVerb, ...) belong to the
    # protocol and never reach the console (decision I-35).
    return {c for c in codes if re.fullmatch(r"[a-z][a-z0-9_]*", c)}, dynamic


# The AppError raised with a code that is not written at the call: each is
# reviewed here, its codes reach the scan by another way.
KNOWN_DYNAMIC_SITES = {
    # The code of the job that failed (``job.error_code``): AppError codes,
    # or the executor's own (``JOB_CODES``).
    "app/admin_ui/omeka_routes.py:state.error_code or 'cancelled'",
    "app/admin_ui/omeka_routes.py:state.error_code",
    # ``space_code=`` / ``code=`` literals at the callers (scanned above).
    "app/update/backup.py:code",
    "app/publication/history.py:code",
}


def test_the_scan_finds_codes_raised_every_way() -> None:
    codes, _ = _scan_codes()
    # Literal, subclass, connector taxonomy, keyword, default, dict.
    for code in (
        "invalid_parameter",
        "publication_changed",
        "config_store_invalid",
        "backend_access_denied",
        "rollback_widens",
        "backup_insufficient_space",
        "update_insufficient_space",
        "rate_limited",
    ):
        assert code in codes, code


def test_every_dynamic_error_site_is_known() -> None:
    _, dynamic = _scan_codes()
    assert dynamic == KNOWN_DYNAMIC_SITES


def test_every_error_code_has_an_entry_in_french_and_in_english() -> None:
    codes, _ = _scan_codes()
    codes |= JOB_CODES
    assert len(codes) > 90
    missing_en = sorted(c for c in codes if f"errors.{c}" not in EN)
    missing_fr = sorted(c for c in codes if f"errors.{c}" not in FR)
    assert not missing_en, missing_en
    assert not missing_fr, missing_fr
    for code in codes:
        assert EN[f"errors.{code}"] != FR[f"errors.{code}"], code


def test_the_error_catalogue_holds_no_stale_code() -> None:
    codes, _ = _scan_codes()
    known = codes | JOB_CODES
    own = {"title", "back", "code", "detail", "unknown", "csrf", "login"}
    stale = sorted(
        k for k in error_messages.EN if k.split(".")[1] not in known and k.split(".")[1] not in own
    )
    assert not stale, stale


# ---------------------------------------------------------------------------
# The simple mode: no technical words
# ---------------------------------------------------------------------------

_BANNED = re.compile(
    r"\b(" + "|".join(re.escape(w) for w in BANNED_SIMPLE_WORDS) + r")\b", re.IGNORECASE
)


def test_simple_mode_texts_have_no_technical_word() -> None:
    found = [
        f"{lang}:{k}: {m.group(0)}"
        for lang, catalogue in (("en", EN), ("fr", FR))
        for k, v in catalogue.items()
        if not k.startswith(EXPERT_PREFIXES)
        for m in [_BANNED.search(v)]
        if m
    ]
    assert not found, found


class _Visible(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "title"}:
            self._skip += 1
        self.parts.extend(v for n, v in attrs if n in _VISIBLE_ATTRIBUTES and v)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "title"} and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def _visible(page: str) -> str:
    parser = _Visible()
    parser.feed(page)
    return " ".join(" ".join(parser.parts).split())


@pytest.fixture()
def signed_in(client: TestClient, admin_ui_session: str) -> Iterator[TestClient]:
    yield client


@pytest.mark.parametrize("lang", ["fr", "en"])
@pytest.mark.parametrize("path", SIMPLE_PAGES)
def test_simple_pages_show_no_technical_word(signed_in: TestClient, path: str, lang: str) -> None:
    response = signed_in.get(f"{path}?lang={lang}")
    assert response.status_code == 200, path
    assert f'<html lang="{lang}">' in response.text
    text = _visible(response.text)
    assert not _BANNED.search(text), (path, _BANNED.search(text))
    assert 'id="expert-banner"' not in response.text
    assert not is_expert(path)


@pytest.mark.parametrize("path", EXPERT_PAGES)
def test_expert_pages_are_labelled(signed_in: TestClient, path: str) -> None:
    assert is_expert(path)
    for lang in ("fr", "en"):
        response = signed_in.get(f"{path}?lang={lang}")
        assert response.status_code in {200, 303}, path
        if response.status_code == 200:
            assert 'id="expert-banner"' in response.text
            assert translator(lang)("admin.expert.label") in _visible(response.text)


def test_the_navigation_shows_the_expert_mode_apart(signed_in: TestClient) -> None:
    page = signed_in.get("/admin/ui?lang=fr").text
    expert = page[page.index('class="nav-expert"') :]
    assert "Mode expert" in expert
    for href in ("/admin/ui/config", "/admin/ui/setup/backend", "/admin/ui/usage"):
        assert f'href="{href}"' in expert
    simple = page[: page.index('class="nav-expert"')]
    assert 'href="/admin/ui/keys"' in simple
    assert 'href="/admin/ui/config"' not in simple
    assert all(path.startswith("/admin/ui/") for path in EXPERT_PATHS)


@pytest.mark.parametrize("path", ["/admin/login", "/", "/about", *SIMPLE_PAGES, *EXPERT_PAGES])
def test_every_page_renders_in_french_without_an_english_sentence(
    signed_in: TestClient, path: str
) -> None:
    response = signed_in.get(f"{path}?lang=fr")
    assert response.status_code == 200, path
    text = _visible(response.text)
    english = [
        v
        for k, v in EN.items()
        if v != FR[k] and " " in v and "{" not in v and len(v) > 24 and v in text
    ]
    assert not english, (path, english[:3])


# ---------------------------------------------------------------------------
# Errors by code (I-35)
# ---------------------------------------------------------------------------


def test_an_error_is_said_by_its_code_in_the_operator_language() -> None:
    exc = AppError("backup_not_found", "No backup named x", {"name": "x"}, 404)
    assert ui_error(exc, translator("fr")).text == FR["errors.backup_not_found"]
    assert ui_error(exc, translator("en")).text == EN["errors.backup_not_found"]
    assert ui_error(exc, translator("fr")).detail is None
    assert ui_error(exc, translator("fr"), expert=True).detail == "No backup named x"


def test_a_subject_picks_its_own_entry() -> None:
    exc = AppError("conflict", "API key 'a' already exists", {"key_id": "a"}, 409)
    assert catalogue_key(exc.code, exc.details) == "errors.conflict.key_id"
    assert catalogue_key("conflict", {}) == "errors.conflict"


def test_a_code_missing_from_the_catalogue_is_generic_with_the_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    exc = AppError("made_up_code", "An English sentence", {}, 400)
    shown = ui_error(exc, translator("fr"))
    assert "made_up_code" in shown.text
    assert "An English sentence" not in shown.text
    assert shown.text == FR[UNKNOWN_KEY].format(code="made_up_code")
    assert catalogue_key("made_up_code") is None


def test_the_page_escapes_what_an_error_carries() -> None:
    from app.admin_ui.routes import templates

    text = error_text("x<b>y</b>", translator("en"))
    assert "x<b>y</b>" in text  # the code, interpolated as it is
    page = templates.env.get_template("_notices.html").render(
        error=UiError(text, "x<b>y</b>", "<i>English</i>"), t=translator("en"), expert=True
    )
    assert "<b>" not in page and "<i>" not in page
    assert "x&lt;b&gt;y&lt;/b&gt;" in page and "&lt;i&gt;English&lt;/i&gt;" in page


def test_a_refusal_shows_the_catalogue_text_and_english_only_in_expert_mode(
    signed_in: TestClient, admin_ui_session: str
) -> None:
    signed_in.cookies.set(LANG_COOKIE, "fr")
    # Simple mode: the keys page refuses a bad name.
    simple = signed_in.post(
        "/admin/ui/keys/create", data={"csrf_token": admin_ui_session, "key_id": "bad name!"}
    )
    assert simple.status_code == 400
    assert FR["errors.invalid_parameter.key_id"] in _visible(simple.text)
    assert 'lang="en"' not in simple.text.split('id="page-error"')[1].split("</div>")[0]
    # Expert mode: the expert configuration refuses the same name, with the code.
    signed_in.post("/admin/ui/setup/start", data={"csrf_token": admin_ui_session})
    expert = signed_in.post(
        "/admin/ui/imports/add",
        data={"csrf_token": admin_ui_session, "label": "x", "kind": "nope"},
    )
    assert expert.status_code == 400
    assert FR["imports.error.kind"] in _visible(expert.text)
    assert 'id="expert-banner"' in expert.text


def test_the_error_page_is_translated(signed_in: TestClient) -> None:
    signed_in.cookies.set(LANG_COOKIE, "fr")
    page = signed_in.post("/admin/ui/setup/start", data={"csrf_token": "wrong"})
    assert page.status_code == 403
    assert FR["errors.csrf"] in _visible(page.text)
    assert FR["errors.title"] in _visible(page.text)


def test_the_api_keeps_english_messages_and_stable_codes(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    response = client.post(
        "/admin/v1/keys",
        json={"key_id": "bad name!"},
        headers={**admin_headers, "Accept-Language": "fr-FR,fr;q=0.9"},
    )
    assert response.status_code == 400
    body = response.json()["error"]
    assert body["code"] == "invalid_parameter"
    assert body["message"] not in FR.values()
    assert body["message"].isascii()


# ---------------------------------------------------------------------------
# The language choice: a preview before the configuration changes
# ---------------------------------------------------------------------------


def test_choosing_the_language_changes_only_the_operator_until_confirmed(
    signed_in: TestClient, admin_ui_session: str
) -> None:
    before = container.config_manager.config.default_language
    page = signed_in.post(
        "/admin/ui/setup/language", data={"csrf_token": admin_ui_session, "lang": "fr"}
    )
    assert page.status_code == 200
    assert page.cookies.get(LANG_COOKIE) == "fr"
    assert '<html lang="fr">' in page.text
    assert 'id="language-preview"' in page.text
    assert container.config_manager.config.default_language == before
    done = signed_in.post(
        "/admin/ui/setup/language",
        data={"csrf_token": admin_ui_session, "lang": "fr", "confirm": "default"},
        follow_redirects=False,
    )
    assert done.status_code == 303
    assert container.config_manager.config.default_language == "fr"
    again = signed_in.post(
        "/admin/ui/setup/language", data={"csrf_token": admin_ui_session, "lang": "fr"}
    )
    assert 'id="language-preview"' not in again.text


# ---------------------------------------------------------------------------
# Dates and numbers
# ---------------------------------------------------------------------------


def test_dates_numbers_and_sizes_follow_the_language() -> None:
    moment = "2026-12-15T14:05:09+01:00"
    assert format_date(moment, "en") == "15 Dec 2026, 13:05 UTC"
    assert format_date(moment, "fr") == "15 déc. 2026, 13:05 UTC"
    assert format_date(None, "fr", unknown="—") == "—"
    assert format_date("not a date", "fr") == "not a date"
    assert format_number(1234567, "en") == "1,234,567"
    assert format_number(1234567, "fr") == "1\u202f234\u202f567"
    assert format_number(2.5, "fr", digits=1) == "2,5"
    assert format_size(3 * 1048576 // 2, "en") == "1.5 MiB"
    assert format_size(3 * 1048576 // 2, "fr") == "1,5 Mio"


def test_the_keys_page_dates_follow_the_language(
    signed_in: TestClient, admin_ui_session: str
) -> None:
    signed_in.post(
        "/admin/ui/keys/create", data={"csrf_token": admin_ui_session, "key_id": "partner_a"}
    )
    fr = signed_in.get("/admin/ui/keys?lang=fr").text
    en = signed_in.get("/admin/ui/keys?lang=en").text
    months_fr = ("janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.")
    assert any(f" {m} 20" in fr for m in (*months_fr, "oct.", "nov.", "déc."))
    assert re.search(r"\d{1,2} [A-Z][a-z]{2} 20\d\d, \d\d:\d\d UTC", en)
