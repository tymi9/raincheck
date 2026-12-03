"""RainCheck: should I irrigate this field? Streamlit app (plan Block 4).

    streamlit run app.py

Two modes. **Replay** shows saved real agent runs (`data/demo_runs/`, no API call,
open to anyone). **Live** runs the agent (Claude Haiku, paid) and needs the passcode
`RAINCHECK_DEMO_PASSCODE`; without one configured, live mode stays off.

Every number on the page comes from the calculator or approval JSON (`ui/view.py`);
the agent's text is shown escaped, and numbers it wrote outside the checked final
answer are labelled. While the agent works, every widget is disabled, so a click
cannot start a second run that spends again.
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from agent import loop, schemas, tools
from core import budget, guardrails
from ui import access, charts, demo_runs, ready, runtime, view

st.set_page_config(page_title="RainCheck", page_icon="💧", layout="wide")
budget.load_settings()

SS = st.session_state
for key, value in {"mode": "Replay a saved run", "run": None, "pending": None, "busy": False, "live_runs": 0,
                   "unlocked": False, "flash": None, "flash_error": None, "run_id": None,
                   "started": False}.items():
    SS.setdefault(key, value)

CROP_KEYS = ("maize", "potato", "sugar_beet")
NO_CROP = "—"
WATER_LABELS = {"well": "Well", "canal_river": "Canal or river", "municipal": "Municipal supply",
                "none": "No water source", "unknown": "Not sure"}
VERDICT_BOX = {"YES": (st.success, ":material/check_circle:"), "MARGINAL": (st.warning, ":material/balance:"),
               "NO": (st.error, ":material/block:"), "SYSTEM_CHOICE": (st.info, ":material/water_drop:")}
LIVE = "Live analysis"
REPLAY = "Replay a saved run"


# ---------------------------------------------------------------- actions (button callbacks)

def _queue(action: dict) -> None:
    SS.pending, SS.busy, SS.flash_error = action, True, None


def _form_from_state() -> dict:
    form: dict = {}
    if SS.get("f_loc_mode") == "Place name":
        form["place_name"] = (SS.get("f_place") or "").strip()
    else:
        form["lat"], form["lon"] = SS.get("f_lat"), SS.get("f_lon")
    form["ha"] = SS.get("f_ha")
    crops = [c for c in (SS.get("f_crop1"), SS.get("f_crop2"), SS.get("f_crop3")) if c and c != NO_CROP]
    form["crops"] = crops
    form["water_source"] = SS.get("f_water")
    yields = {c: SS.get(f"f_y_{c}") for c in dict.fromkeys(crops) if SS.get(f"f_y_{c}")}
    if yields:
        form["typical_yields"] = yields
    notes = (SS.get("f_notes") or "").strip()
    if notes:
        form["notes"] = notes
    return form


def on_start() -> None:
    if access.live_runs_left(SS.live_runs) <= 0:
        SS.flash_error = "This session has used all its live analyses. Replays are still open."
        return
    _queue({"action": "start", "form": _form_from_state()})


def on_approve(proposed: list[dict], editor_key: str) -> None:
    rows = view.approval_rows({"approval": {"proposed": proposed}})
    edited = (SS.get(editor_key) or {}).get("edited_rows") or {}
    values = {}
    for pos, change in edited.items():
        if "Value" in change:
            values[rows[int(pos)]["id"]] = change["Value"]
    try:
        edits = view.edits_from_table(proposed, values)
    except ValueError as e:
        SS.flash_error = str(e)
        return
    _queue({"action": "approve", "approved": True, "edits": edits})


def on_reject_assumptions() -> None:
    _queue({"action": "approve", "approved": False, "edits": {}})


def on_reply(text: str | None = None, confirm: bool = False) -> None:
    text = (text if text is not None else SS.get("f_reply") or "").strip()
    if not text:
        SS.flash_error = "Write a reply first."
        return
    _queue({"action": "reply", "text": text, "confirm": confirm})


def on_pin() -> None:
    lat, lon = SS.get("f_lat"), SS.get("f_lon")
    if lat is None or lon is None:
        SS.flash_error = "Click your field on the map first, or type its coordinates."
        return
    _queue({"action": "pin", "lat": lat, "lon": lon})


def on_unlock() -> None:
    SS.unlocked = access.passcode_ok(SS.get("f_passcode"))
    SS.flash_error = None if SS.unlocked else "Wrong passcode."


def on_new() -> None:
    SS.run, SS.flash, SS.flash_error = None, None, None


def on_get_started() -> None:
    SS.started = True


def on_about() -> None:
    SS.started = False


def on_ready_location(lat: float, lon: float) -> None:
    """The weather service's free limit is used up: a new analysis at a pin whose weather is already
    downloaded, with the farmer's own field size, crops, water source, yields and notes."""
    if access.live_runs_left(SS.live_runs) <= 0:
        SS.flash_error = "This session has used all its live analyses. Replays are still open."
        return
    form = {k: v for k, v in (SS.run.trace["input"] if SS.run else _form_from_state()).items() if k != "place_name"}
    form["lat"], form["lon"] = lat, lon
    _prefill(form)
    _queue({"action": "start", "form": form})


def on_correct_in_form() -> None:
    form = SS.run.trace["input"] if SS.run else {}
    _prefill(form)
    SS.run = None


def _prefill(form: dict) -> None:
    if form.get("place_name"):
        SS.f_loc_mode, SS.f_place = "Place name", form["place_name"]
    else:
        SS.f_loc_mode, SS.f_lat, SS.f_lon = "Map pin", form.get("lat"), form.get("lon")
    SS.f_ha = form.get("ha")
    crops = list(form.get("crops") or []) + [NO_CROP, NO_CROP]
    SS.f_crop1, SS.f_crop2, SS.f_crop3 = crops[0], crops[1], crops[2]
    SS.f_water = form.get("water_source") or "unknown"
    for c in CROP_KEYS:
        SS[f"f_y_{c}"] = (form.get("typical_yields") or {}).get(c)
    SS.f_notes = form.get("notes") or ""


def run_pending() -> None:
    """Run the queued agent step inside a status box with the live step log. Nothing
    else on the page is clickable meanwhile."""
    action = SS.pending
    # The page stays where the farmer clicked (the bottom of the form or the approval table):
    # bring the live step log into view (real use 2026-12-03).
    components.html(view.SCROLL_TOP_HTML, height=0)
    box = st.status("RainCheck is working on your field…", expanded=True)
    log = box.empty()

    def on_step(trace: dict) -> None:
        lines = view.step_log(trace)
        log.markdown("\n".join(f"{_icon(x)} {x['text']}" for x in lines) or "Reading your field…")

    if not access.LIVE_LOCK.acquire(blocking=False):
        SS.pending, SS.busy = None, False
        SS.flash_error = "Another live analysis is running on this server. Try again in a minute."
        st.rerun()
    try:
        if action["action"] == "start":
            SS.live_runs += 1
            SS.run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            client = runtime.make_client()
            SS.run = loop.start_run(action["form"], client=client, services=runtime.make_services(client),
                                    on_step=on_step)
            if SS.run.status == "rejected":
                SS.live_runs -= 1  # rejected before any model call
        elif action["action"] == "approve":
            SS.run = loop.resume_after_approval(SS.run, approved=action["approved"], edits=action["edits"],
                                                on_step=on_step)
        elif action["action"] == "reply":
            SS.run = loop.resume_with_reply(SS.run, action["text"], confirm_yields=action["confirm"], on_step=on_step)
        elif action["action"] == "pin":
            SS.run = loop.resume_with_pin(SS.run, action["lat"], action["lon"], on_step=on_step)
        runtime.save_run(SS.run, SS.run_id or "unknown")
    except ValueError as e:  # a bad edit at the approval gate or a pin outside PL/ES: the run is unchanged
        SS.flash_error = str(e)
    except Exception as e:  # missing key, network, anything else: shown in plain words, never silent
        print(f"RainCheck run stopped: {type(e).__name__}: {e}", file=sys.stderr)
        SS.flash_error = ("The analysis stopped because of a technical problem. Please start a new analysis; if it "
                          "happens again, try later.")
    finally:
        access.LIVE_LOCK.release()
        SS.pending, SS.busy = None, False
    st.rerun()


# ---------------------------------------------------------------- sidebar

def sidebar() -> None:
    with st.sidebar:
        st.header("RainCheck")
        st.radio("Mode", [REPLAY, LIVE], key="mode", disabled=SS.busy, on_change=on_new)
        if SS.mode == LIVE:
            if not access.live_configured():
                st.info("Live analysis is off on this server (no passcode configured). Replays work.")
            elif not SS.unlocked:
                st.text_input("Passcode for live analysis", type="password", key="f_passcode", disabled=SS.busy)
                st.button("Unlock", on_click=on_unlock, disabled=SS.busy)
            else:
                st.caption(f"Live analyses left in this session: {access.live_runs_left(SS.live_runs)}")
            st.button("New analysis", on_click=on_new, disabled=SS.busy or SS.run is None)
        st.divider()
        try:
            st.caption(f"API spend on this server: ${budget.spent_usd():.2f} of ${budget.cap_usd():.2f} cap")
        except Exception:
            st.caption("API spend: not available")
        if SS.mode == LIVE and SS.run is not None:
            st.caption(f"This analysis: ${SS.run.trace['cost_usd']:.4f}, {SS.run.trace['turns']} model turns")
        st.button("About RainCheck", on_click=on_about, disabled=SS.busy or not SS.started)


# ---------------------------------------------------------------- form

def _empty(key: str) -> dict:
    """Start a number input empty, unless the session already holds its value (a value
    argument as well would make Streamlit warn about two sources)."""
    return {} if key in SS else {"value": None}


def map_pin() -> None:
    """Click the map to fill the coordinates; the inputs below stay editable."""
    try:
        import folium
        from streamlit_folium import st_folium

        lat, lon = SS.get("f_lat"), SS.get("f_lon")
        center = [lat, lon] if lat is not None and lon is not None else [46.0, 5.0]
        m = folium.Map(location=center, zoom_start=6 if lat is not None else 4)
        if lat is not None and lon is not None:
            folium.Marker([lat, lon]).add_to(m)
        out = st_folium(m, height=320, use_container_width=True, returned_objects=["last_clicked"], key="map")
        click = (out or {}).get("last_clicked")
        if click and click != SS.get("_last_click"):
            SS._last_click = click
            SS.f_lat, SS.f_lon = round(click["lat"], 4), round(click["lng"], 4)
            st.rerun()
    except Exception:
        st.caption("The map could not load: type the coordinates instead.")


def field_form() -> None:
    st.subheader("Your field")
    st.radio("Location", ["Map pin", "Place name"], key="f_loc_mode", horizontal=True)
    if SS.get("f_loc_mode", "Map pin") == "Map pin":
        map_pin()
        c1, c2 = st.columns(2)
        c1.number_input("Latitude", key="f_lat", format="%.4f", placeholder="click the map", **_empty("f_lat"))
        c2.number_input("Longitude", key="f_lon", format="%.4f", placeholder="click the map", **_empty("f_lon"))
    else:
        st.text_input("Place name (town or village in Poland or Spain)", key="f_place")
    with st.form("field"):
        st.number_input("Field size (ha)", key="f_ha", min_value=0.0, step=1.0, placeholder="e.g. 40", **_empty("f_ha"))
        st.caption("Crop, or crop rotation in order")
        c1, c2, c3 = st.columns(3)
        crop_name = (lambda c: view.CROP_NAMES.get(c, c))
        c1.selectbox("Year 1", CROP_KEYS, key="f_crop1", format_func=crop_name)
        c2.selectbox("Year 2 (optional)", (NO_CROP, *CROP_KEYS), key="f_crop2", format_func=crop_name)
        c3.selectbox("Year 3 (optional)", (NO_CROP, *CROP_KEYS), key="f_crop3", format_func=crop_name)
        st.selectbox("Water source", guardrails.WATER_SOURCES, key="f_water", format_func=WATER_LABELS.get)
        st.caption("Typical yield without irrigation, if you know it (t/ha; only crops in your rotation are used)")
        cols = st.columns(3)
        for col, c in zip(cols, CROP_KEYS):
            col.number_input(view.CROP_NAMES[c], key=f"f_y_{c}", min_value=0.0, step=0.5, **_empty(f"f_y_{c}"))
        st.text_area("Notes (optional): soil, well depth, anything the advisor should know", key="f_notes",
                     max_chars=1000)
        st.form_submit_button("Check my field", type="primary", on_click=on_start)


# ---------------------------------------------------------------- run screens

def _icon(line: dict) -> str:
    return "⏳" if line.get("pending") else "✅" if line["ok"] else "⚠️"


def step_log_expander(trace: dict) -> None:
    lines = view.step_log(trace)
    if not lines:
        return
    with st.expander(f"What the assistant did ({len(lines)} steps)"):
        for x in lines:
            st.markdown(f"{_icon(x)} {x['text']}"
                        + (f" — {view.md_escape(x['error'])}" if x["error"] else ""))


def agent_text(text: str) -> None:
    """Agent text that passed the code check (view.question, view.agent_note, view.final_problems):
    its markdown stripped, then escaped (view.agent_markdown)."""
    st.markdown(view.agent_markdown(text))


def approval_table(trace: dict, *, editable: bool) -> None:
    approval = trace["approval"]
    rows = view.approval_rows(trace)
    df = pd.DataFrame(rows)
    if not df["Check"].astype(bool).any():
        df = df.drop(columns="Check")  # an empty column only takes room from the units
    config = {"id": None, "What": st.column_config.TextColumn(width=240),
              "Value": st.column_config.NumberColumn(format="%g", width=90),
              "Unit": st.column_config.TextColumn(width=170), "From": st.column_config.TextColumn(width=180)}
    height = table_height(len(df))
    if not editable:
        st.dataframe(df, hide_index=True, column_config=config, height=height)
        return
    for note in approval.get("notes") or []:
        st.info(view.md_escape(note))
    for line in view.flag_lines(trace):
        st.warning(view.md_escape(line))
    key = f"approval_{approval['assumptions_id']}"
    st.data_editor(df, key=key, hide_index=True, column_config=config, height=height,
                   disabled=[c for c in df.columns if c != "Value"])
    c1, c2 = st.columns([1, 1])
    c1.button("Approve and calculate", type="primary", on_click=on_approve, args=(approval["proposed"], key))
    c2.button("Ask for other assumptions", on_click=on_reject_assumptions)
    with st.expander("Details for advisors: where each value comes from"):
        assumption_sources(trace)


def assumption_sources(trace: dict) -> None:
    rows = view.approval_sources(trace)
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True,
                     column_config={"Link": st.column_config.LinkColumn(display_text="open")})


MONEY = st.column_config.NumberColumn(format="localized")


def table_height(n_rows: int) -> int:
    """Tall enough to show every row without an inner scroll bar."""
    return 35 * (n_rows + 1) + 3


def systems_table(rows: list[dict]) -> None:
    """The three systems side by side (view.side_by_side): one column per system, one row per measure."""
    df = pd.DataFrame(view.side_by_side(rows))
    st.dataframe(df, height=table_height(len(df)), column_config={"_index": st.column_config.TextColumn(width=300)})


def scenario_section(trace: dict) -> None:
    calc = trace["calculator"]
    names = view.scenario_names(calc)
    st.markdown("#### The three systems, tested three ways")
    st.caption(f"Tested with {'; '.join(n[0].lower() + n[1:] for n in names.values())}. Total profit: what the "
               "system earns over its life after paying for itself, in today's money. Payback: with past weather.")
    systems_table(view.scenario_table(calc))


def season_chart(trace: dict, series: dict | None, system: str) -> None:
    calc = trace["calculator"]
    names = view.scenario_names(calc)
    scen = st.segmented_control("Weather and prices", list(names), format_func=names.get, default="historical",
                                key="chart_scenario") or "historical"
    st.plotly_chart(charts.net_benefit_chart(series, calc, system, scen), key=f"chart_{scen}")
    st.caption(charts.chart_caption(calc, system, scen))
    with st.expander("The chart as a table"):
        st.dataframe(pd.DataFrame(charts.season_rows(series, system, scen)), hide_index=True,
                     column_config={charts.SEASON_PROFIT: MONEY})


def system_comparison(trace: dict) -> None:
    """Where the crop is practically always irrigated: the systems by yearly cost per hectare of field."""
    st.markdown("#### The systems compared, cheapest first")
    st.caption("Yearly cost per hectare of the whole field = the investment spread over the system's life + its "
               "running cost (water, energy, labour, upkeep, drip tape) + the harvest lost on any area it does not "
               "water, at your approved crop price. Averages per year with past weather.")
    systems_table(view.system_choice_table(trace["calculator"]))


def advisor_upper_estimate(trace: dict, series: dict | None) -> None:
    """The profit against growing the crop without water: an upper estimate, for the advisor."""
    system = view.shown_system(trace)
    with st.expander("For your advisor: the profit, as an upper estimate"):
        if system in trace["calculator"]["systems"]:
            st.markdown(view.md_escape(view.upper_estimate_note(trace["calculator"], system)))
        scenario_section(trace)
        if series and system:
            season_chart(trace, series, system)


def advisor_details(trace: dict) -> None:
    """Technical terms, model facts and the source of every assumption, folded away."""
    calc = trace.get("calculator")
    with st.expander("Details for advisors: model, technical terms and sources"):
        advisor_more_text(trace.get("final"))
        if calc:
            st.markdown("**The three systems in technical terms** (historical climate unless named)")
            systems_table(view.advisor_table(calc))
            st.markdown("\n".join("- " + view.md_escape(n) for n in view.advisor_notes(calc)))
        else:
            st.markdown("No calculation was run on this field.")
        if view.approval_sources(trace):
            st.markdown("**Where each assumption comes from**")
            assumption_sources(trace)


def verdict_box(verdict: str, h: dict | None, recommended: bool) -> None:
    box, icon = VERDICT_BOX[verdict]
    line = ""
    if h and verdict == "NO":  # "Recommended" under a NO read as a contradiction (screenshot review)
        line = f" · Closest to paying off: {h['system_name']}"
    elif h:
        line = (f" · Recommended: {h['system_name']}" if recommended or verdict == "SYSTEM_CHOICE"
                else f" · Best of the three systems: {h['system_name']}")
    if verdict == "SYSTEM_CHOICE":  # the headline already says "which system, not whether"
        box(f"**{view.VERDICT_TEXT[verdict]}**{line}", icon=icon)
    else:
        box(f"**{view.VERDICT_TITLE[verdict]}**: {view.VERDICT_TEXT[verdict]}{line}", icon=icon)


def why_section(trace: dict) -> None:
    st.markdown("#### Why")
    reasons, _ = schemas.farmer_part(trace["final"])  # at most 3; any more are in the advisor details
    for r in reasons:
        agent_text(r)
    st.caption(view.why_caption(trace))


def system_choice_screen(trace: dict, series: dict | None) -> None:
    final, h = trace["final"], view.headline(trace)
    verdict_box("SYSTEM_CHOICE", h, True)
    if h:
        m = st.columns(3)
        m[0].metric("Investment", view.eur(h["capex_eur"]))
        m[1].metric("Running cost per year", view.eur(h["running_cost_eur"]),
                    help="Water, energy, labour, upkeep and drip tape: the average of past seasons.")
        m[2].metric("Yearly cost per hectare", view.eur(h["yearly_cost_eur_per_field_ha"]),
                    help="Investment spread over the system's life + running cost + harvest lost on any unwatered "
                         "area, per hectare of the whole field.")
        m = st.columns(3)
        m[0].metric("Water per year", f"{h['water_m3_mean']:,.0f} m³", help="Average of past seasons.")
        m[1].metric("Water in a dry year", f"{h['water_m3_dry_year']:,.0f} m³")
        m[2].metric("Area watered", f"{h['coverage']:.0%}",
                    help=f"{view.waters_text(h['irrigated_ha'], h['field_ha'], h['coverage'])} of the field.")
    why_section(trace)
    system_comparison(trace)
    advisor_upper_estimate(trace, series)
    keep_in_mind(final)
    sources_section(trace)


def keep_in_mind(final: dict) -> None:
    _, caveats = schemas.farmer_part(final)  # essential warnings + the first others up to 3; all in the advisor details
    if caveats:
        st.markdown("#### Keep in mind")
        for c in caveats:
            agent_text(c)


def advisor_more_text(final: dict | None) -> None:
    """What the farmer does not read on the page: reasons after the third, and every caveat."""
    more_reasons, more_caveats = schemas.advisor_only(final or {})
    if more_reasons:
        st.markdown("**More reasons from the assistant**")
        st.markdown("\n".join("- " + view.agent_markdown(r) for r in more_reasons))
    if more_caveats:
        st.markdown(f"**Everything to keep in mind** ({len(final['caveats']) - len(more_caveats)} of them "
                    "are shown above under Keep in mind)")
        st.markdown("\n".join("- " + view.agent_markdown(c) for c in final["caveats"]))


def result_screen(trace: dict, series: dict | None) -> None:
    final, calc = trace["final"], trace["calculator"]
    if view.final_problems(trace):  # a saved answer the fixed runtime would refuse is never shown
        st.error("This answer does not pass the current code checks, so it is not shown. Start a new analysis.")
        return
    if final["verdict"] == "SYSTEM_CHOICE":
        system_choice_screen(trace, series)
        return
    h = view.headline(trace)
    verdict_box(final["verdict"], h, bool(final.get("recommended_system")))
    if h:
        m = st.columns(3)
        m[0].metric("Investment", view.eur(h["capex_eur"]), help=f"{h['system_name']} for the whole field, "
                    "with the pump and water connection.")
        m[1].metric("Total profit", view.eur(h["npv_eur"]),
                    help=f"{view.TOTAL_PROFIT_HELP} With the weather of {h['first_year']}–{h['last_year']}.")
        m[2].metric("Payback (years)", view.payback_years(h["payback_years"], h["lifetime_years"]),
                    help="Years until the extra harvest has paid back the investment, with past weather.")
        m = st.columns(3)
        m[0].metric("Water per year", f"{h['water_m3_mean']:,.0f} m³", help="Average of past seasons.")
        m[1].metric("Water in a dry year", f"{h['water_m3_dry_year']:,.0f} m³")
        m[2].metric("Extra harvest", f"{h['yield_gain_t_ha']:g} t/ha",
                    delta=f"+{h['yield_gain_pct']:g}%" if h["yield_gain_pct"] else None,
                    help="Average extra yield per hectare from watering, against the same field without water.")
    why_section(trace)
    if h and series:
        st.markdown("#### Season by season")
        season_chart(trace, series, h["system"])
    scenario_section(trace)
    if h:
        per_crop = view.per_crop_table(calc, h["system"])
        if per_crop:
            st.markdown("**Which crops earn the profit** (past weather)")
            st.dataframe(pd.DataFrame(per_crop), hide_index=True, column_config={
                "Share of the profit": st.column_config.NumberColumn(format="percent"),
                "Profit from watering per season (EUR)": MONEY})
    keep_in_mind(final)
    sources_section(trace)


def sources_section(trace: dict) -> None:
    srcs = view.sources(trace)
    if not srcs:
        return
    st.markdown("#### Sources")
    for s in srcs:
        title = view.agent_markdown(s["title"])
        if s["linked"]:
            st.markdown(f"- [{title}]({s['url']})")
        else:
            st.markdown(f"- {title}" + (f" ({view.md_escape(s['url'])}, not linked: not found in the data used)"
                                        if s["url"] else ""))


def escalation_screen(trace: dict) -> None:
    esc = trace["escalation"]
    st.error("**Expert review needed.** RainCheck will not give a verdict on this field without an advisor.", icon=":material/support_agent:")
    st.markdown("#### Why")
    for r in esc.get("reasons") or []:
        st.markdown("- " + view.md_escape(r))
    note = view.agent_note(trace)
    if note:
        st.markdown("#### The assistant's note")
        agent_text(note)
        st.caption("Written by the assistant; code checked that its numbers come from the data.")
    elif esc.get("agent_note") or esc.get("withheld_note"):
        st.caption("The assistant's note did not pass the code check, so it is not shown.")
    if trace.get("calculator") and trace["calculator"].get("system_choice"):
        st.info(view.VERDICT_TEXT["SYSTEM_CHOICE"], icon=VERDICT_BOX["SYSTEM_CHOICE"][1])
        system_comparison(trace)
        advisor_upper_estimate(trace, None)
    elif trace.get("calculator"):
        scenario_section(trace)
    # the summary as normal page content, then the same text as a .txt file (real use 2026-12-03, fix 3
    # and its follow-up: the monospace box first used here was hard to read)
    st.markdown("#### Summary for your advisor")
    st.caption("The same summary is in the text file below.")
    st.markdown(view.summary_markdown(esc.get("handoff") or "", note_ok=view.agent_note(trace) is not None))
    st.download_button("Download the summary for your advisor (text file)",
                       data=view.summary_text(trace).encode("utf-8"),
                       file_name=view.SUMMARY_FILE_NAME, mime=view.SUMMARY_MIME, on_click="ignore")


def question_screen(trace: dict, *, live: bool) -> None:
    msg = view.question(trace)
    if msg is None:  # only a saved trace from before the fixes can get here
        st.warning("The assistant's message did not pass the code check, so it is not shown. Start a new analysis.")
        return
    with st.chat_message("assistant"):
        agent_text(msg)
    approval = trace.get("approval") or {}
    if approval.get("proposed") and not approval.get("approved"):
        # The farmer asked for other assumptions: show what they are changing (real use 2026-12-03).
        st.markdown("**Your current assumptions**: say which values to change and to what.")
        approval_table(trace, editable=False)
    if not live:
        return
    state = SS.run
    if state is not None and state.ctx.unconfirmed_yields:
        c1, c2 = st.columns(2)
        c1.button("My yield is right", type="primary", on_click=on_reply,
                  kwargs={"text": "I confirm my typical yield as entered.", "confirm": True})
        c2.button("Correct it in the form", on_click=on_correct_in_form)
        return
    candidates = view.place_candidates(trace) if state is not None and not state.ctx.history else []
    for c in candidates:
        label = f"{c['name']} ({', '.join(x for x in (c.get('region'), c.get('district')) if x)}, {c['country']})"
        st.button(label, key=f"cand_{c['id']}", on_click=on_reply,
                  kwargs={"text": f"I mean {label} (candidate {c['id']})."})
    with st.form("reply"):
        st.text_input("Your reply", key="f_reply")
        st.form_submit_button("Send", on_click=on_reply)


def location_screen(trace: dict, *, live: bool) -> None:
    """The place was not found: a map pin instead of another question (real use 2026-12-03)."""
    with st.chat_message("assistant"):
        st.markdown(view.md_escape(trace["messages_to_user"][-1] if trace.get("messages_to_user")
                                   else "Please put a pin on your field on the map."))
    if not live:
        return
    map_pin()
    c1, c2 = st.columns(2)
    c1.number_input("Latitude", key="f_lat", format="%.4f", placeholder="click the map", **_empty("f_lat"))
    c2.number_input("Longitude", key="f_lon", format="%.4f", placeholder="click the map", **_empty("f_lon"))
    st.button("Use this pin", type="primary", on_click=on_pin)


def weather_limit_screen() -> None:
    """Open-Meteo's free tier refused the download twice: the plain message and the ready pins as buttons."""
    places = ready.ready_locations()
    if not places:
        st.error(ready.NOTHING_READY, icon=":material/cloud_off:")
        return
    st.error(tools.WEATHER_LIMIT, icon=":material/cloud_off:")
    st.caption("The weather for these places is already downloaded, so they load at once. RainCheck keeps your "
               "field size, crops and water source.")
    cols = st.columns(3)
    for i, p in enumerate(places):
        cols[i % 3].button(p["name"], key=f"ready_{i}", on_click=on_ready_location, args=(p["lat"], p["lon"]),
                           disabled=SS.busy, width="stretch")


def render_run(trace: dict, series: dict | None, *, live: bool) -> None:
    status = trace["status"]
    step_log_expander(trace)
    if status == "awaiting_approval" and live:
        st.subheader("Check the assumptions")
        st.caption("Change any value you know better, then approve. Nothing is calculated before you approve.")
        approval_table(trace, editable=True)
    elif status == "needs_user_input":
        question_screen(trace, live=live)
    elif status == "needs_location":
        location_screen(trace, live=live)
    elif status == "done":
        result_screen(trace, series)
    elif status == "escalated":
        escalation_screen(trace)
    elif status == "rejected":
        for m in trace.get("messages_to_user") or []:
            st.warning(view.md_escape(m))
    elif status == "error" and live and trace.get("error_kind") == tools.WEATHER_RATE_LIMIT:
        weather_limit_screen()
    elif status == "error":
        st.error(view.md_escape(view.error_text(trace)))
    else:
        st.warning("This step was interrupted. Start a new analysis.")
    if status in ("done", "escalated") and trace.get("approval") and trace["approval"].get("final"):
        with st.expander("Assumptions used (as you approved them)"):
            approval_table(trace, editable=False)
    if status in ("done", "escalated"):
        advisor_details(trace)
    if live and status in ("done", "escalated", "rejected", "error"):
        st.button("Start a new analysis", on_click=on_new, key="new_bottom")


# ---------------------------------------------------------------- page

LANDING_SYSTEMS = (
    ("Drip", "Tape along every row waters the roots, with the least water; the tape is replaced each season. "
             "Fits row crops such as potato and sugar beet, scarce water and any field shape."),
    ("Hose-reel sprinkler", "A rain gun on a hose reel crosses the field strip by strip and moves between fields; "
                            "it uses the most water and energy. Fits small or irregular fields."),
    ("Centre pivot", "A long sprinkler arm turns around a central tower on its own; little work, but square "
                     "fields keep dry corners. Fits large, regular fields."),
)


def landing() -> None:
    """What RainCheck is, before the form (real use 2026-12-03)."""
    st.subheader("What RainCheck does")
    st.markdown("RainCheck tells you whether watering one field pays off, and which irrigation system suits it. "
                "It covers maize, potato and sugar beet in Poland and Spain. It runs your field through its own "
                "weather history, the climate expected in the coming decades and today's crop and energy prices. "
                "An AI assistant gathers the data and explains the result, but every number comes from a "
                "calculator and nothing is calculated before you approve the assumptions.")
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("How it works")
        st.markdown("1. **Your field's location**: a pin on the map or a place name, with the field size, crop "
                    "and water source.\n"
                    "2. **The data**: the field's weather and climate (Open-Meteo), official crop and electricity "
                    "prices (Eurostat) and, where those are missing, prices from the web.\n"
                    "3. **You check the assumptions**: prices, costs and soil in one table. Change what you know "
                    "better, then approve.\n"
                    "4. **The verdict**: yes, no or only in some cases, with the best system, the investment, the "
                    "total profit and the payback. Unclear cases go to an expert instead.")
    with c2:
        st.subheader("What you need")
        st.markdown("- Where the field is: a map pin or the nearest town\n"
                    "- The field size in hectares\n"
                    "- The crop, or your crop rotation\n"
                    "- Your water source: well, canal or river, or municipal supply\n"
                    "- If you know it: your typical yield without irrigation")
    st.subheader("The three irrigation systems")
    cols = st.columns(3)
    for col, (name, text) in zip(cols, LANDING_SYSTEMS):
        with col.container(border=True):
            st.markdown(f"**{name}**")
            st.markdown(text)
    st.info("RainCheck is a first check, not an irrigation design: it tells you whether it is worth asking an "
            "installer for a design and a quote. Water permits, pipes and pumps are for the installer.",
            icon=":material/info:")
    st.button("Get started", type="primary", on_click=on_get_started)


def footer() -> None:
    st.divider()
    st.caption("Weather: Open-Meteo (ERA5 and CMIP6 data), CC BY 4.0. Prices: Eurostat. RainCheck is a first "
               "check for a decision, not an irrigation design or a quote.")


def main() -> None:
    sidebar()
    st.title("💧 RainCheck")
    st.caption("Should I irrigate this field? Maize, potato and sugar beet in Poland and Spain, checked against "
               "the field's own weather history, official prices and the climate to 2050.")
    if SS.pending:
        run_pending()
        return
    if not SS.started:
        landing()
        footer()
        return
    if SS.flash_error:
        st.error(view.md_escape(SS.flash_error))
    if SS.mode == REPLAY:
        runs = demo_runs.load_demo_runs()
        choice = st.selectbox("Saved run", range(len(runs)), format_func=lambda i: runs[i]["label"], key="replay")
        run = runs[choice]
        approved = (run["trace"].get("approval") or {}).get("approved")
        st.info(f"A saved real run of the assistant ({run['model']}, from `{run['source']}`)"
                + (", with the assumptions approved as proposed" if approved else "")
                + ". Replaying it makes no API call. Saved runs keep the assistant's wording of the day.")
        render_run(run["trace"], run["series"], live=False)
    elif not access.live_configured() or not SS.unlocked:
        st.info("Live analysis needs the passcode (sidebar). Meanwhile, replay a saved run.")
    elif SS.run is None:
        field_form()
    else:
        series = (SS.run.ctx.calc_full or {}).get("series")
        render_run(SS.run.trace, series, live=True)
    footer()


main()
