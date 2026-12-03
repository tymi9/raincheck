"""Real use 2026-12-03, fix 3: the advisor summary download and the copyable summary.

The farmer's file arrived named like "50d24c2b-d388-4451-8183-808f72ae51df". The app ran in
the browser the Playwright MCP controls, which saves every download under a GUID; the
app's file name was not the cause, but the name was also "raincheck-expert-review.txt".
Now the file is "raincheck-summary.txt", served as "text/plain; charset=utf-8" with
`Content-Disposition: attachment; filename="raincheck-summary.txt"`, and the escalation
screen shows the same text in a read-only box with a copy button. These tests check what
Streamlit stores and what its own media route sends; tests/browser/summary_download.js
checks the downloaded file name in Chromium. No API, no network."""
import asyncio
from pathlib import Path

import pytest
from starlette.requests import Request
from streamlit.runtime.media_file_storage import MediaFileKind
from streamlit.runtime.memory_media_file_storage import MemoryMediaFileStorage
from streamlit.testing.v1 import AppTest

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


def test_escalation_screen_shows_the_summary_in_a_copyable_box():
    at, trace = escalated_replay()
    summary = view.summary_text(trace)
    boxes = [c for c in at.code if c.value == summary.strip()]  # st.code drops the final line break
    assert len(boxes) == 1  # st.code: read-only, with a copy button
    assert boxes[0].language in (None, "", "text", "plaintext")
    captions = " ".join(c.value for c in at.caption)
    assert "copy" in captions.lower()
