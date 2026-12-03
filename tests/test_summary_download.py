"""Real use 2026-12-03, fix 3: the advisor summary download and the summary on the page.

The farmer's file arrived named like "50d24c2b-d388-4451-8183-808f72ae51df". The app ran in
the browser the Playwright MCP controls, which saves every download under a GUID; the
app's file name was not the cause, but the name was also "raincheck-expert-review.txt".
Now the file is "raincheck-summary.txt", served as "text/plain; charset=utf-8" with
`Content-Disposition: attachment; filename="raincheck-summary.txt"`, and the escalation
screen shows the same summary as normal page content (headings, bullets, tables; follow-up the
same day: the monospace box that came first was hard to read). These tests check what
Streamlit stores and what its own media route sends; tests/browser/summary_download.js
checks the downloaded file name and the page in Chromium. No API, no network."""
import asyncio
import re
from pathlib import Path

import pytest
from starlette.requests import Request
from streamlit.runtime.media_file_storage import MediaFileKind
from streamlit.runtime.memory_media_file_storage import MemoryMediaFileStorage
from streamlit.testing.v1 import AppTest

from core import guardrails
from ui import demo_runs, view

APP = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture(autouse=True)
def no_real_client(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("tests must never build a real Anthropic client")

    monkeypatch.setattr("core.budget.make_client", refuse)


@pytest.fixture
def stored(monkeypatch):
    """Every file the app hands to Streamlit's media storage during the AppTest run."""
    files = []
    original = MemoryMediaFileStorage.load_and_get_id

    def spy(self, path_or_data, mimetype, kind, filename=None):
        files.append({"data": path_or_data, "mimetype": mimetype, "kind": kind, "filename": filename})
        return original(self, path_or_data, mimetype, kind, filename)

    monkeypatch.setattr(MemoryMediaFileStorage, "load_and_get_id", spy)
    return files


def escalated_replay():
    at = AppTest.from_file(APP, default_timeout=30).run()
    next(b for b in at.button if b.label == "Get started").click().run()
    runs = demo_runs.load_demo_runs()
    i = next(i for i, r in enumerate(runs) if r["trace"]["status"] == "escalated")
    at.selectbox(key="replay").set_value(i).run()
    return at, runs[i]["trace"]


def serve(file: dict) -> tuple[int, dict, bytes]:
    """Status, headers and body of Streamlit's own /media route for a stored file."""
    from streamlit.web.server.starlette.starlette_routes import create_media_routes

    storage = MemoryMediaFileStorage("/media")
    file_id = storage.load_and_get_id(file["data"], file["mimetype"], file["kind"], file["filename"])
    url = storage.get_url(file_id)
    route = next(r for r in create_media_routes(storage, None) if "GET" in (r.methods or ()))
    scope = {"type": "http", "method": "GET", "path": url, "raw_path": url.encode(), "query_string": b"",
             "headers": [], "path_params": {"file_id": url.rsplit("/", 1)[1]}}
    response = asyncio.run(route.endpoint(Request(scope)))
    return response.status_code, {k.lower(): v for k, v in response.headers.items()}, bytes(response.body)


def test_summary_text_is_the_plain_handoff():
    trace = next(r["trace"] for r in demo_runs.load_demo_runs() if r["trace"]["status"] == "escalated")
    assert view.summary_text(trace) == view.plain_text(trace["escalation"]["handoff"])
    assert view.summary_text({"escalation": {}}) == ""


def test_escalation_download_is_raincheck_summary_txt(stored):
    at, trace = escalated_replay()
    downloads = [f for f in stored if f["kind"] == MediaFileKind.DOWNLOADABLE]
    assert len(downloads) == 1
    file = downloads[0]
    assert file["filename"] == "raincheck-summary.txt" == view.SUMMARY_FILE_NAME
    assert isinstance(file["data"], bytes) and file["data"].decode("utf-8") == view.summary_text(trace)
    button = at.get("download_button")[0]
    assert "text file" in button.proto.label
    assert button.proto.url.endswith(".txt")  # a fallback name that still opens, should a client ignore the header


def test_media_route_sends_the_name_and_text_plain_utf8(stored):
    escalated_replay()
    file = next(f for f in stored if f["kind"] == MediaFileKind.DOWNLOADABLE)
    status, headers, body = serve(file)
    assert status == 200
    assert headers["content-disposition"] == 'attachment; filename="raincheck-summary.txt"'
    assert headers["content-type"] == "text/plain; charset=utf-8"
    assert body == file["data"]


# ---------------------------------------------------------------- the summary as page content
# (follow-up, 2026-12-03: the monospace box was hard to read; the summary is now normal page content)

def unescape(md: str) -> str:
    return re.sub(r"\\(.)", r"\1", md)


def file_lines(trace: dict) -> list[str]:
    """The lines of the downloaded file that carry text (no title, no underline rules)."""
    lines = view.summary_text(trace).splitlines()[2:]
    return [x.removeprefix("• ").strip() for x in lines if x.strip() and not set(x.strip()) <= {"-", "=", " "}]


def walk(node):
    yield node
    for child in getattr(node, "children", {}).values():
        yield from walk(child)


def test_summary_markdown_has_headings_bullets_and_the_file_text():
    trace = next(r["trace"] for r in demo_runs.load_demo_runs() if r["trace"]["status"] == "escalated")
    md = view.summary_markdown(trace["escalation"]["handoff"])
    assert "RainCheck: expert review needed" not in unescape(md)  # the page has its own heading
    assert "##### Field" in md and "##### Why it needs an expert" in md and "##### Water permit" in md
    assert re.search(r"^- Water source\\?: none$", md, re.M)  # a bullet, as on the rest of the page
    page = unescape(md)
    for line in file_lines(trace):  # the same text as the file
        assert line in page, line


def test_summary_markdown_keeps_tables():
    trace = demo_runs.load_demo_runs()[0]["trace"]
    handoff = guardrails.handoff_summary(trace, country="PL")
    md = view.summary_markdown(handoff)
    assert "| Assumption | Value | Unit | Status | Source |" in md
    assert re.search(r"^\|(?: ?-{3,} ?\|){5}$", md, re.M)  # the header rule
    assert "##### Assumptions" in md
    rows = (trace.get("approval") or {}).get("final") or []
    table = [x for x in md.split("##### Assumptions")[1].split("#####")[0].splitlines() if x.startswith("|")]
    assert len(table) == 2 + len(rows)  # header, rule, one line per assumption: the |---| line is no data row
    assert not [x for x in table if "\\-\\-" in x]


def test_summary_markdown_does_not_link_urls():
    """Sources are cut at 120 characters (a cut URL is a broken link) and may come from a web page."""
    url = "https://evil.example/a-long-path"
    trace = {"input": {"lat": 52.4, "lon": 16.9, "ha": 600, "crops": ["maize"], "water_source": "well"},
             "escalation": {"reasons": ["Over 500 ha."]},
             "approval": {"final": [{"label": "Maize price", "value": 180, "unit": "EUR/t", "status": "web",
                                     "source": f"Web page {url}, see www.evil.example"}]}}
    md = view.summary_markdown(guardrails.handoff_summary(trace))
    assert "://" not in unescape(md) and "www." not in unescape(md)  # markdown links bare URLs
    assert url in unescape(md).replace("\u200b", "") and "www.evil.example" in unescape(md).replace("\u200b", "")


def test_summary_markdown_shows_untrusted_text_literally():
    trace = {"input": {"place_name": "[win](https://evil.example) ![x](https://evil.example/t.png) <b>bold</b> # head",
                       "ha": 600, "crops": ["maize"], "water_source": "well"},
             "escalation": {"reasons": ["Over 500 ha."], "agent_note": "**Call** [me](https://evil.example)"}}
    md = view.summary_markdown(guardrails.handoff_summary(trace))
    assert "](" not in md.replace("\\]\\(", "") and "![" not in md and "<b>" not in md
    assert "evil.example" not in md and "place name: win x <b>bold</b> # head" in unescape(md)  # as in the file
    assert "Call me" in unescape(md)  # the assistant's markdown is stripped, as everywhere on the page


def test_summary_markdown_leaves_out_a_note_that_fails_the_page_check():
    trace = {"input": {"lat": 52.4, "lon": 16.9, "ha": 600, "crops": ["maize"], "water_source": "well"},
             "escalation": {"reasons": ["Over 500 ha."], "agent_note": "It would make EUR 9,999,999."}}
    handoff = guardrails.handoff_summary(trace)
    assert "9,999,999" in handoff
    md = view.summary_markdown(handoff, note_ok=False)
    assert "9,999,999" not in unescape(md) and "##### Why it needs an expert" in md
    assert "not shown" in unescape(md)


def test_escalation_screen_shows_the_summary_as_page_content():
    at, trace = escalated_replay()
    assert len(at.code) == 0  # no monospace box
    md = view.summary_markdown(trace["escalation"]["handoff"], note_ok=view.agent_note(trace) is not None)
    nodes = list(walk(at.main))
    summary = [i for i, n in enumerate(nodes) if getattr(n, "type", "") == "markdown" and n.value == md]
    heading = [i for i, n in enumerate(nodes) if getattr(n, "type", "") == "markdown"
               and n.value == "#### Summary for your advisor"]
    button = [i for i, n in enumerate(nodes) if getattr(n, "type", "") == "download_button"]
    assert len(summary) == 1 and len(heading) == 1 and len(button) == 1
    assert heading[0] < summary[0] < button[0]  # heading, summary, then the download below it
