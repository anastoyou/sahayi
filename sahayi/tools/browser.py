"""Control a dedicated Microsoft Edge window through Playwright.

It has its own profile, so sign-ins are kept but the user's normal browser is untouched.
"""

from __future__ import annotations

import os
import threading
from typing import Any, Literal
from urllib.parse import urlparse

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright

from sahayi.core.config import data_dir
from sahayi.core.permissions import Risk
from sahayi.core.registry import ToolError, ToolResult, tool

from .input import label_risk

SNAPSHOT = """() => {
  document.querySelectorAll('[data-sahayi]').forEach(
    e => e.removeAttribute('data-sahayi'));
  const selector = 'a[href],button,input:not([type=hidden]),textarea,select,' +
    'summary,[role=button],[role=link],[role=tab],[role=menuitem],' +
    '[role=checkbox],[role=option],[contenteditable=true]';
  const elements = [];
  for (const e of document.querySelectorAll(selector)) {
    if (elements.length === 200) break;
    const box = e.getBoundingClientRect();
    if (!box.width || !box.height ||
        getComputedStyle(e).visibility === 'hidden') continue;
    const type = (e.getAttribute('type') || '').toLowerCase();
    const isButton = ['submit', 'button', 'reset'].includes(type);
    const label = e.getAttribute('aria-label') ||
      (e.labels && e.labels[0] && e.labels[0].innerText) || e.innerText ||
      e.placeholder || e.title || (isButton && e.value) || e.name || '';
    const ref = elements.length + 1;
    e.setAttribute('data-sahayi', ref);
    const row = {ref, tag: e.tagName.toLowerCase(), type,
      label: label.trim().replace(/\\s+/g, ' ').slice(0, 150)};
    if ('value' in e && !isButton && type !== 'password' && e.value)
      row.value = String(e.value).slice(0, 150);
    row.search = type === 'search' || e.getAttribute('role') === 'searchbox' ||
      ['q', 'query', 'search', 'search_query'].includes(e.name) ||
      !!e.closest('[role=search]');
    elements.push(row);
  }
  return {title: document.title,
    text: (document.body ? document.body.innerText : '').slice(0, 12000), elements};
}"""

_playwright: Any = None
_context: Any = None
_page: Any = None
_thread: int | None = None
_elements: dict[int, dict[str, Any]] = {}


def _set_page(page: Any) -> None:
    global _page
    _page = page
    _elements.clear()


def _shut_down() -> None:
    global _playwright, _context, _page
    if _thread == threading.get_ident():
        for close in (_context and _context.close, _playwright and _playwright.stop):
            try:
                if close:
                    close()
            except Exception:
                pass  # The user may already have closed the window
    _playwright = _context = _page = None
    _elements.clear()


def _start() -> None:
    global _playwright, _context, _thread
    _shut_down()
    _thread = threading.get_ident()
    _playwright = sync_playwright().start()
    try:
        _context = _playwright.chromium.launch_persistent_context(
            str(data_dir() / "browser"),
            channel="msedge",
            headless=os.environ.get("SAHAYI_HEADLESS") == "1",
            no_viewport=True,
        )
    except BrowserError as exc:
        _shut_down()
        raise ToolError(
            "The browser did not start. Close any earlier assistant browser window "
            f"and try again. Details: {exc}"
        ) from exc
    _context.set_default_timeout(15_000)
    _context.set_default_navigation_timeout(30_000)
    _context.on("page", _set_page)
    _set_page(_context.pages[0] if _context.pages else _context.new_page())


def _current(start: bool = False) -> Any:
    # Playwright objects only work on the thread that created them.
    if _context is not None and _thread == threading.get_ident():
        try:
            if _page is None or _page.is_closed():
                pages = _context.pages
                _set_page(pages[-1] if pages else _context.new_page())
            _page.title()  # Fails if the browser has gone away
            return _page
        except BrowserError:
            pass
    if not start:
        raise ToolError("The browser is not open. Call browser_open first.")
    _start()
    return _page


def _snapshot() -> dict[str, Any]:
    page = _current()
    data = page.evaluate(SNAPSHOT)
    _elements.clear()
    for row in data["elements"]:
        _elements[row["ref"]] = dict(row)
        del row["search"]
    return {"url": page.url, **data}


def _settle() -> dict[str, Any]:
    _current().wait_for_timeout(500)
    page = _current()
    try:
        page.wait_for_load_state("domcontentloaded")
        return _snapshot()
    except BrowserError:
        # The page can navigate while it is being read
        page.wait_for_timeout(1000)
        return _snapshot()


def _locate(ref: int) -> Any:
    page = _current()
    if ref not in _elements:
        raise ToolError("Unknown element. Call browser_read for current numbers.")
    return page.locator(f'[data-sahayi="{ref}"]')


def _click_risk(arguments: dict[str, Any]) -> Risk:
    return label_risk(_elements.get(arguments["ref"], {}).get("label", ""))


def _type_risk(arguments: dict[str, Any]) -> Risk:
    row = _elements.get(arguments["ref"], {})
    if row.get("type") == "password":
        return Risk.SENSITIVE
    if arguments["submit"] and not row.get("search"):
        return Risk.SENSITIVE  # Submitting a form can send or buy something
    return Risk.CHANGE


@tool(risk=Risk.CHANGE, timeout=90)
def browser_open(url: str, new_tab: bool = False) -> dict[str, Any]:
    """Open a web page in the assistant's browser and read it."""
    if "://" not in url:
        url = "https://" + url
    if urlparse(url).scheme.lower() not in ("http", "https"):
        raise ToolError("Only http and https addresses can be opened.")
    page = _current(start=True)
    if new_tab:
        page = _context.new_page()
        _set_page(page)
    page.goto(url, wait_until="domcontentloaded")
    return _settle()


@tool()
def browser_read() -> dict[str, Any]:
    """Read the current page: its text and its numbered links, buttons and fields."""
    return _snapshot()


@tool()
def browser_screenshot() -> ToolResult:
    """See the visible part of the current web page."""
    page = _current()
    return ToolResult(True, {"url": page.url}, page.screenshot())


@tool(risk=_click_risk)
def browser_click(ref: int) -> dict[str, Any]:
    """Click an element by its number, then read the resulting page."""
    _locate(ref).click()
    return _settle()


@tool(risk=_type_risk)
def browser_type(ref: int, text: str, submit: bool = False) -> dict[str, Any]:
    """Fill a field or choose a dropdown option. submit presses Enter afterwards."""
    field = _locate(ref)
    if _elements[ref]["tag"] == "select":
        field.select_option(label=text)
    else:
        field.fill(text)
    if submit:
        field.press("Enter")
    return _settle()


@tool()
def browser_scroll(direction: Literal["up", "down", "top", "bottom"]) -> dict[str, Any]:
    """Scroll the current web page, then read it."""
    _current().evaluate(
        """direction => {
          const step = window.innerHeight * 0.8;
          if (direction === 'top') window.scrollTo(0, 0);
          else if (direction === 'bottom')
            window.scrollTo(0, document.documentElement.scrollHeight);
          else window.scrollBy(0, direction === 'down' ? step : -step);
        }""",
        direction,
    )
    return _settle()


@tool(risk=Risk.CHANGE)
def browser_back() -> dict[str, Any]:
    """Go back to the previous web page."""
    _current().go_back(wait_until="domcontentloaded")
    return _settle()


@tool()
def browser_tabs() -> list[dict[str, Any]]:
    """List the tabs open in the assistant's browser."""
    current = _current()
    return [
        {"tab": i, "title": page.title(), "url": page.url, "active": page == current}
        for i, page in enumerate(_context.pages, 1)
    ]


@tool(risk=Risk.CHANGE)
def browser_switch_tab(tab: int) -> dict[str, Any]:
    """Switch to a tab listed by browser_tabs."""
    _current()
    pages = _context.pages
    if not 1 <= tab <= len(pages):
        raise ToolError("There is no such tab. Call browser_tabs.")
    _set_page(pages[tab - 1])
    _page.bring_to_front()
    return _snapshot()


@tool(risk=Risk.CHANGE)
def browser_close() -> str:
    """Close the assistant's browser and all its tabs."""
    _shut_down()
    return "Browser closed"