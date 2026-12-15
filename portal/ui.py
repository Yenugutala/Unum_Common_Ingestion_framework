import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from core import repo, scheduler, state  # noqa: E402
from core.config import PR_MODE  # noqa: E402
from mock_sources import navalink  # noqa: E402

STATUS_ICON = {"SUBMITTED": "📝", "PENDING_APPROVAL": "⏳", "APPROVED": "✅", "REJECTED": "⛔", "PR_OPEN": "🔀",
               "PR_FAILED": "❌", "MERGED": "🟣", "LIVE": "🟢", "PUBLISH_FAILED": "❌"}
JOURNEY = ["SUBMITTED", "PENDING_APPROVAL", "APPROVED", "PR_OPEN", "MERGED", "LIVE"]
RUN_COLORS = {"SUCCESS": "🟢", "SUCCESS_WITH_DLQ": "🟡", "FAILED_SCHEMA": "🔴", "FAILED_DQ": "🔴",
              "FAILED_GUARD": "🔴", "FAILED": "🔴", "EXTRACTED": "🟠", "STARTED": "🔵", "LOADING": "🔵"}


@st.cache_resource
def _boot():
    state.init()
    repo.repo()
    navalink.seed()
    scheduler.start()
    return True


def page(title, icon, caption=None):
    st.set_page_config(page_title=title, page_icon=icon, layout="wide")
    _boot()
    st.sidebar.caption(f"PR mode: **{PR_MODE}** · scheduler running")
    st.title(f"{icon} {title}")
    if caption:
        st.caption(caption)


def badge(status):
    return f"{STATUS_ICON.get(status, '•')} {status}"


def journey(status):
    reached = JOURNEY.index(status) if status in JOURNEY else -1
    cols = st.columns(len(JOURNEY))
    for i, (c, step) in enumerate(zip(cols, JOURNEY)):
        mark = "✅" if i <= reached else ("⛔" if status in ("REJECTED", "PR_FAILED", "PUBLISH_FAILED")
                                          and i == reached + 1 else "○")
        c.markdown(f"**{mark}**  \n{step.replace('_', ' ').title()}")
