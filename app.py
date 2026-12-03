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

from agent import loop
from core import budget, guardrails
from ui import access, charts, demo_runs, runtime, view

st.set_page_config(page_title="RainCheck", page_icon="💧", layout="wide")
budget.load_settings()

SS = st.session_state
for key, value in {"mode": "Replay a saved run", "run": None, "pending": None, "busy": False, "live_runs": 0,
                   "unlocked": False, "flash": None, "flash_error": None, "run_id": None}.items():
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


def on_ask() -> None:
    text = (SS.get("f_question") or "").strip()
    if not text:
        SS.flash_error = "Write your question first."
        return
    if access.live_runs_left(SS.live_runs) <= 0:
        SS.flash_error = "This session has used all its live analyses."
        return
    _queue({"action": "start", "form": {"message": text}})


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
    box = st.status("RainCheck is working on your field…", expanded=True)
    log = box.empty()

    def on_step(trace: dict) -> None:
        lines = view.step_log(trace)
        log.markdown("\n".join(f"{'✅' if x['ok'] else '⚠️'} {x['text']}" for x in lines) or "Reading your field…")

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
    with st.expander("Or just ask a question"):
        st.text_area("Your question", key="f_question", max_chars=1000)
        st.button("Ask", on_click=on_ask)


# ---------------------------------------------------------------- run screens

def step_log_expander(trace: dict) -> None:
    lines = view.step_log(trace)
    if not lines:
        return
    with st.expander(f"What the assistant did ({len(lines)} steps)"):
        for x in lines:
            st.markdown(f"{'✅' if x['ok'] else '⚠️'} {x['text']}"
                        + (f" — {view.md_escape(x['error'])}" if x["error"] else ""))


def agent_text(text: str) -> None:
    """Agent text that passed the code check (view.question, view.agent_note, view.final_problems):
    its markdown stripped, then escaped (view.agent_markdown)."""
    st.markdown(view.agent_markdown(text))


def approval_table(trace: dict, *, editable: bool) -> None:
    approval = trace["approval"]
    rows = view.approval_rows(trace)
    df = pd.DataFrame(rows)
    config = {"id": None, "Value": st.column_config.NumberColumn(format="%g"),
              "Link": st.column_config.LinkColumn(display_text="open")}
    if not editable:
        st.dataframe(df, hide_index=True, column_config=config)
        return
    for note in approval.get("notes") or []:
        st.info(view.md_escape(note))
    for rid, flag in (approval.get("flags") or {}).items():
        st.warning(view.md_escape(f"{rid}: {flag}"))
    key = f"approval_{approval['assumptions_id']}"
    st.data_editor(df, key=key, hide_index=True, column_config=config,
                   disabled=[c for c in df.columns if c != "Value"])
    c1, c2 = st.columns([1, 1])
    c1.button("Approve and calculate", type="primary", on_click=on_approve, args=(approval["proposed"], key))
    c2.button("Ask for other assumptions", on_click=on_reject_assumptions)


def scenario_section(trace: dict) -> None:
    calc = trace["calculator"]
    names = view.scenario_names(calc)
    st.markdown("**All systems in all three scenarios**: " + "; ".join(names.values()) + ". NPV is what the "
                "system earns over its life after paying for itself, in today's money; payback is in the "
                "historical climate.")
    money = st.column_config.NumberColumn(format="localized")
    table = pd.DataFrame(view.scenario_table(calc))
    st.dataframe(table, hide_index=True,
                 column_config={c: money for c in table.columns if "(EUR)" in c})


def season_chart(trace: dict, series: dict | None, system: str) -> None:
    calc = trace["calculator"]
    names = view.scenario_names(calc)
    scen = st.segmented_control("Scenario", list(names), format_func=names.get, default="historical",
                                key="chart_scenario") or "historical"
    st.plotly_chart(charts.net_benefit_chart(series, calc, system, scen), key=f"chart_{scen}")
    st.caption(charts.chart_caption(calc, system, scen))
    with st.expander("The chart as a table"):
        st.dataframe(pd.DataFrame(charts.season_rows(series, system, scen)), hide_index=True,
                     column_config={"Net benefit (EUR)": st.column_config.NumberColumn(format="localized")})


def system_comparison(trace: dict) -> None:
    """Where the crop is practically always irrigated: the systems by yearly cost per hectare of field."""
    st.markdown("#### The systems compared")
    st.caption("Yearly cost per hectare of the whole field = the investment spread over the system's life + its "
               "running cost (water, energy, labour, maintenance, yearly parts) + the harvest lost on any area it "
               "does not water, at the approved crop price. Historical climate, averages per year.")
    money = st.column_config.NumberColumn(format="localized")
    table = pd.DataFrame(view.system_choice_table(trace["calculator"]))
    st.dataframe(table, hide_index=True,
                 column_config={c: money for c in table.columns if "(EUR)" in c or "(m³)" in c})


def advisor_upper_estimate(trace: dict, series: dict | None) -> None:
    """The profit against growing the crop without water: an upper estimate, for the advisor."""
    system = view.shown_system(trace)
    with st.expander("For your advisor: profit as an upper estimate"):
        if system in trace["calculator"]["systems"]:
            st.markdown(view.md_escape(view.upper_estimate_note(trace["calculator"], system)))
        scenario_section(trace)
        if series and system:
            season_chart(trace, series, system)


def system_choice_screen(trace: dict, series: dict | None) -> None:
    final, h = trace["final"], view.headline(trace)
    box, icon = VERDICT_BOX["SYSTEM_CHOICE"]
    system_line = f" · Recommended: {h['system_name']}" if h else ""
    box(f"**Which system, not whether.** {view.VERDICT_TEXT['SYSTEM_CHOICE']}{system_line}", icon=icon)
    if h:
        m = st.columns(3)
        m[0].metric("Up-front investment", view.eur(h["capex_eur"]))
        m[1].metric("Running cost per year (average)", view.eur(h["running_cost_eur"]))
        m[2].metric("Yearly cost per ha of field", view.eur(h["yearly_cost_eur_per_field_ha"]))
        m = st.columns(3)
        m[0].metric("Water per year (average)", f"{h['water_m3_mean']:,.0f} m³")
        m[1].metric("Water in a dry year", f"{h['water_m3_dry_year']:,.0f} m³")
        m[2].metric("Waters", view.waters_text(h["irrigated_ha"], h["field_ha"], h["coverage"]))
    st.markdown("#### Why")
    for r in final["reasons"]:
        agent_text(r)
    st.caption("Written by the assistant; every number in it was checked against the calculator by code.")
    system_comparison(trace)
    advisor_upper_estimate(trace, series)
    if final.get("caveats"):
        st.markdown("#### Keep in mind")
        for c in final["caveats"]:
            agent_text(c)
    sources_section(trace)


def result_screen(trace: dict, series: dict | None) -> None:
    final, calc = trace["final"], trace["calculator"]
    if view.final_problems(trace):  # a saved answer the fixed runtime would refuse is never shown
        st.error("This answer does not pass the current code checks, so it is not shown. Start a new analysis.")
        return
    if final["verdict"] == "SYSTEM_CHOICE":
        system_choice_screen(trace, series)
        return
    h = view.headline(trace)
    box, icon = VERDICT_BOX[final["verdict"]]
    system_line = ""
    if h:
        system_line = (f" · Recommended: {h['system_name']}" if final.get("recommended_system")
                       else f" · Best of the three systems: {h['system_name']}")
    box(f"**{final['verdict']}**: {view.VERDICT_TEXT[final['verdict']]}{system_line}", icon=icon)
    if h:
        m = st.columns(3)
        m[0].metric("Up-front investment", view.eur(h["capex_eur"]))
        m[1].metric(f"NPV, {h['first_year']}–{h['last_year']} climate", view.eur(h["npv_eur"]))
        m[2].metric("Payback", view.payback_text(h["payback_years"], h["lifetime_years"]))
        m = st.columns(3)
        m[0].metric("Water per year (average)", f"{h['water_m3_mean']:,.0f} m³")
        m[1].metric("Water in a dry year", f"{h['water_m3_dry_year']:,.0f} m³")
        m[2].metric("Yield gain", f"{h['yield_gain_t_ha']:g} t/ha",
                    delta=f"+{h['yield_gain_pct']:g}%" if h["yield_gain_pct"] else None)
    st.markdown("#### Why")
    for r in final["reasons"]:
        agent_text(r)
    st.caption("Written by the assistant; every number in it was checked against the calculator by code.")
    if h and series:
        st.markdown("#### Season by season")
        season_chart(trace, series, h["system"])
    scenario_section(trace)
    if h:
        per_crop = view.per_crop_table(calc, h["system"])
        if per_crop:
            st.markdown("**Which crops carry the benefit** (historical climate)")
            st.dataframe(pd.DataFrame(per_crop), hide_index=True, column_config={
                "Share of total benefit": st.column_config.NumberColumn(format="percent"),
                "Mean net benefit per season (EUR)": st.column_config.NumberColumn(format="localized")})
    if final.get("caveats"):
        st.markdown("#### Keep in mind")
        for c in final["caveats"]:
            agent_text(c)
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
    st.download_button("Download the summary for your advisor (Markdown)", data=esc.get("handoff") or "",
                       file_name="raincheck-expert-review.md", mime="text/markdown")


def question_screen(trace: dict, *, live: bool) -> None:
    msg = view.question(trace)
    if msg is None:  # only a saved trace from before the fixes can get here
        st.warning("The assistant's message did not pass the code check, so it is not shown. Start a new analysis.")
        return
    with st.chat_message("assistant"):
        agent_text(msg)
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
    elif status == "error":
        st.error(view.md_escape(view.error_text(trace)))
    else:
        st.warning("This step was interrupted. Start a new analysis.")
    if status in ("done", "escalated") and trace.get("approval") and trace["approval"].get("final"):
        with st.expander("Assumptions used (as approved)"):
            approval_table(trace, editable=False)
    if live and status in ("done", "escalated", "rejected", "error"):
        st.button("Start a new analysis", on_click=on_new, key="new_bottom")


# ---------------------------------------------------------------- page

def footer() -> None:
    st.divider()
    st.caption("Weather: Open-Meteo (ERA5 reanalysis and CMIP6 climate projections), CC BY 4.0. Prices: Eurostat. "
               "RainCheck is a screening tool for a first decision, not an irrigation design or a quote.")


def main() -> None:
    sidebar()
    st.title("💧 RainCheck")
    st.caption("Should I irrigate this field? Maize, potato and sugar beet in Poland and Spain, checked against "
               "the field's own weather history, official prices and the climate to 2050.")
    if SS.pending:
        run_pending()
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
                + ". Replaying it makes no API call.")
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
