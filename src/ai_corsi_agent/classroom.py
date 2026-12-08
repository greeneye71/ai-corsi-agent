"""Riconoscimento dei moduli e dei controlli di Classroom."""

import re
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import islice
from posixpath import normpath
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from .diagnostics import diagnostic_text

CLASSROOM_URL = "https://classroom.conflavoro.it/"
NEXT_MODULE = "Prossimo modulo"
PRESENCE_TITLE = "Controllo presenza"
PRESENCE_MESSAGE = "Clicca OK per riprendere"
COMPLETION_TITLE = "Bene!"
COMPLETION_MESSAGE = "Hai visionato il video nella sua interezza, ora puoi procedere con il successivo."
INCOMPLETE_TITLE = "Attenzione!!! Ci sono parti non viste."
INCOMPLETE_MESSAGE = re.compile(
    r"^Questo modulo deve essere visto per intero\.\s+.*Mostra/Nascondi dati di tracciamento", re.DOTALL,
)

PRESENCE_SELECTOR = '.swal2-popup.swal2-show[role="dialog"]'
COMPLETION_SELECTOR = '.dialog.modal.is-active[aria-modal="true"]'
DIALOG_SELECTOR = f'{PRESENCE_SELECTOR}, .modal.is-active, dialog[open], [role="dialog"][aria-modal="true"]'

_MODULE_PATH = re.compile(r"/user/user_subscriptions/(\d+)/play_courses/play_modules/(\d+)/?")
_FILE_MODULE_PATH = "/storage/file_modules/"
_ASSESSMENT = re.compile(r"^(?:modulo[\s:]+)?(?:questionari[oa]|quiz|test|verifica)\b", re.I)
_BEGIN_ASSESSMENT = re.compile(r"^(?:inizia|avvia)\s+(?:(?:il|la)\s+)?(?:questionario|quiz|test|verifica)\b", re.I)
_NEXT_LABEL_PREFIX = re.compile(r"^Prossimo modulo\s*[:–-]?\s*", re.I)
_DISABLED_CLASSES = {"disabled", "is-disabled", "ktw:pointer-events-none"}


class Module(StrEnum):
    VIDEO = "video"
    FILE = "file"
    ASSESSMENT = "prova"
    LOGIN = "accesso"
    FINISHED = "corso terminato"
    UNKNOWN = "sconosciuto"


class Dialog(StrEnum):
    PRESENCE = "presenza"
    COMPLETION = "completamento"
    INCOMPLETE = "parti non viste"
    TRANSITION = "in transizione"
    UNKNOWN = "sconosciuto"


@dataclass(frozen=True)
class DialogButton:
    nome: str
    abilitato: bool


@dataclass(frozen=True)
class DialogDetails:
    tipo: str
    titolo: str
    testo: str
    pulsanti: tuple[DialogButton, ...]


@dataclass(frozen=True)
class DialogState:
    kind: Dialog
    can_confirm: bool = False


@dataclass(frozen=True)
class Screen:
    url: str
    title: str = ""
    module: Module = Module.UNKNOWN
    watched: int | None = None
    has_player: bool = False
    next_url: str | None = None
    next_is_assessment: bool = False
    dialog: Dialog | None = None
    dialog_can_confirm: bool = False
    handouts: tuple[str, ...] = ()
    dialog_count: int = field(default=0, compare=False)
    dialog_details: tuple[DialogDetails, ...] = field(default=(), compare=False)
    secondary_dialog: DialogState | None = None


def module_ids(url: str) -> tuple[str, str] | None:
    try:
        address = urlsplit(url)
    except ValueError:
        return None
    if address.scheme == "https" and address.netloc == "classroom.conflavoro.it":
        match = _MODULE_PATH.fullmatch(address.path)
        if match:
            return match.group(1), match.group(2)
    return None


def is_vimeo_player(url: str) -> bool:
    try:
        address = urlsplit(url)
    except ValueError:
        return False
    return address.scheme == "https" and address.netloc == "player.vimeo.com" and address.path.startswith("/video/")


def visible(element: Tag, *, respect_aria_hidden: bool = True) -> bool:
    for ancestor in (element, *element.parents):
        style = str(ancestor.get("style", "")).replace(" ", "").lower()
        if (
            ancestor.has_attr("hidden")
            or (respect_aria_hidden and ancestor.get("aria-hidden") == "true")
            or "display:none" in style
            or "visibility:hidden" in style
        ):
            return False
    return True


def enabled(element: Tag) -> bool:
    return (
        not element.has_attr("disabled")
        and element.get("aria-disabled") != "true"
        and not _DISABLED_CLASSES.intersection(element.get("class", []))
    )


def _dialog_text(element: Tag, limit: int) -> str:
    parts = (
        text.strip() for text in element.strings
        if text.strip() and visible(text.parent)
        and text.find_parent(["script", "style", "template", "textarea", "select"]) is None
        and text.find_parent(attrs={"contenteditable": True}) is None
    )
    return diagnostic_text(" ".join(islice(parts, 60)), limit)


def _describe_dialog(box: Tag) -> DialogDetails:
    classes = set(box.get("class", []))
    kind = "SweetAlert" if "swal2-popup" in classes else "Modale" if "modal" in classes else "Dialogo"
    heading_id = str(box.get("aria-labelledby", "")).split()
    body_id = str(box.get("aria-describedby", "")).split()
    heading = box.find(id=heading_id[0]) if heading_id else None
    body = box.find(id=body_id[0]) if body_id else None
    heading = heading or box.select_one(".swal2-title, .modal-card-title, [role=heading], h1, h2, h3, h4")
    body = body or box.select_one(".swal2-html-container, .modal-card-body, [role=document]") or box
    title = _dialog_text(heading, 120) if heading else diagnostic_text(str(box.get("aria-label", "")), 120)
    buttons = []
    for button in box.select('button, [role="button"], input[type="button"], input[type="submit"]'):
        if not visible(button):
            continue
        label = button.get("aria-label") or button.get("title")
        name = diagnostic_text(str(label), 60) if label else _dialog_text(button, 60)
        buttons.append(DialogButton(name, enabled(button)))
        if len(buttons) == 8:
            break
    return DialogDetails(kind, title, _dialog_text(body, 480), tuple(buttons))


def _classify_dialog(box: Tag) -> DialogState:
    classes = set(box.get("class", []))
    expected_message: str | re.Pattern[str]
    button_label = "OK"
    if "swal2-popup" in classes:
        heading = box.select_one(".swal2-title")
        body = box.select_one(".swal2-html-container")
        expected_title, expected_message = PRESENCE_TITLE, PRESENCE_MESSAGE
        kind, button_selector = Dialog.PRESENCE, "button.swal2-confirm"
    else:
        heading = box.select_one(".modal-card-title")
        body = box.select_one(".modal-card-body")
        expected_title, expected_message = COMPLETION_TITLE, COMPLETION_MESSAGE
        kind, button_selector = Dialog.COMPLETION, ".modal-card-foot button.is-success"
        if "modal" in classes and heading and heading.get_text(" ", strip=True) == INCOMPLETE_TITLE:
            expected_title, expected_message = INCOMPLETE_TITLE, INCOMPLETE_MESSAGE
            kind, button_selector, button_label = Dialog.INCOMPLETE, ".modal-card-foot button", "Ho capito"
    if not heading or heading.get_text(" ", strip=True) != expected_title:
        return DialogState(Dialog.UNKNOWN)
    message = body.get_text(" ", strip=True) if body else ""
    matches = message == expected_message if isinstance(expected_message, str) else bool(expected_message.match(message))
    if not matches:
        return DialogState(Dialog.UNKNOWN)
    if kind is Dialog.PRESENCE and "swal2-show" not in classes:
        return DialogState(Dialog.TRANSITION)
    buttons = [
        button for button in box.select(button_selector)
        if visible(button) and enabled(button) and button.get_text(" ", strip=True) == button_label
    ]
    return DialogState(kind, len(buttons) == 1)


def _active_dialogs(dialogs: list[Tag]) -> tuple[DialogState | None, DialogState | None]:
    if not dialogs:
        return None, None
    if len(dialogs) == 1:
        return _classify_dialog(dialogs[0]), None
    if len(dialogs) == 2:
        pair = {state.kind: state for state in map(_classify_dialog, dialogs)}
        if Dialog.COMPLETION in pair:
            if Dialog.PRESENCE in pair:
                return pair[Dialog.PRESENCE], None
            if Dialog.TRANSITION in pair:
                return pair[Dialog.TRANSITION], None
            if Dialog.INCOMPLETE in pair:
                return pair[Dialog.COMPLETION], pair[Dialog.INCOMPLETE]
    return DialogState(Dialog.UNKNOWN), None


def link_url(base: str, link: Tag) -> str:
    try:
        return urljoin(base, link["href"])
    except ValueError:
        return ""


def is_handout_url(url: str) -> bool:
    try:
        address = urlsplit(url)
    except ValueError:
        return False
    path = unquote(address.path)
    return (
        address.scheme == "https"
        and address.netloc == "classroom.conflavoro.it"
        and normpath(path).startswith(_FILE_MODULE_PATH)
        and "\\" not in path
        and not path.endswith("/")
    )


def read_screen(html: str, url: str) -> Screen:
    document = BeautifulSoup(html, "html.parser")
    main = document.find("main") or document
    dialogs = [tag for tag in document.select(DIALOG_SELECTOR) if visible(tag)]
    # Un dialogo modale può rendere inaccessibili i titoli del modulo sottostante.
    # Usiamo quei titoli per classificarlo e manteniamo i controlli inaccessibili esclusi dalle azioni.
    headings = [
        tag.get_text(" ", strip=True)
        for tag in main.select('h1, h2, [role="heading"]')
        if visible(tag, respect_aria_hidden=not dialogs)
    ]
    title = next((heading for heading in headings if heading.lower().startswith("modulo ")), "")
    if not title:
        title = next((heading for heading in headings if _ASSESSMENT.match(heading)), "")

    module = Module.UNKNOWN
    if any(_ASSESSMENT.match(heading) for heading in headings) or any(
        visible(tag, respect_aria_hidden=not dialogs) and _BEGIN_ASSESSMENT.match(tag.get_text(" ", strip=True))
        for tag in main.select('button, a[href], [role="button"]')
    ):
        module = Module.ASSESSMENT
    elif title.lower().startswith("modulo video:"):
        module = Module.VIDEO
    elif title.lower().startswith("modulo file:"):
        module = Module.FILE
    elif any(visible(tag) for tag in document.select('form input[type="password"]')):
        module = Module.LOGIN
    elif any(heading.rstrip("!.").casefold() in {"corso completato", "corso terminato"} for heading in headings):
        module = Module.FINISHED

    watched = None
    if module is Module.VIDEO:
        for section in main.select(".collapse"):
            content = section.get_text(" ", strip=True)
            seen = re.search(r"Porzioni viste\s+Verdi\s+e non viste\s+Rosse\s+(\d{1,3})%", content, re.I)
            if seen:
                percent = int(seen.group(1))
                watched = percent if percent <= 100 else None
                break

    next_links = [
        tag for tag in main.select("a[href]")
        if tag.get_text(" ", strip=True) == NEXT_MODULE and visible(tag)
    ]
    next_url = None
    next_is_assessment = False
    if len(next_links) == 1:
        link = next_links[0]
        destination = link_url(url, link)
        current_ids, target_ids = module_ids(url), module_ids(destination)
        if enabled(link) and target_ids and (
            not current_ids or (current_ids[0] == target_ids[0] and current_ids != target_ids)
        ):
            next_url = destination
            for candidate in (link, *main.select("a[href]")):
                if link_url(url, candidate) != destination:
                    continue
                labels = [str(candidate.get(attr, "")) for attr in ("data-module-type", "aria-label", "title")]
                labels.append(candidate.get_text(" ", strip=True))
                if any(_ASSESSMENT.match(_NEXT_LABEL_PREFIX.sub("", label.strip())) for label in labels):
                    next_is_assessment = True
                    break

    dialog, secondary = _active_dialogs(dialogs)

    handouts = ()
    if module is Module.FILE and not dialogs:
        targets = (link_url(url, link) for link in main.select("a[href]") if visible(link) and enabled(link))
        handouts = tuple(dict.fromkeys(target for target in targets if is_handout_url(target)))

    return Screen(
        url=url,
        title=title.partition(":")[2].strip() or title,
        module=module,
        watched=watched,
        has_player=any(is_vimeo_player(frame["src"]) for frame in main.select("iframe[src]")),
        next_url=next_url,
        next_is_assessment=next_is_assessment,
        dialog=dialog.kind if dialog else None,
        dialog_can_confirm=dialog.can_confirm if dialog else False,
        handouts=handouts,
        dialog_count=len(dialogs),
        dialog_details=tuple(_describe_dialog(box) for box in dialogs[:3]),
        secondary_dialog=secondary,
    )
