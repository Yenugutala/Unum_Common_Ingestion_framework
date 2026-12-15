import base64
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from core import repo, scheduler, state  # noqa: E402
from mock_sources import navalink  # noqa: E402

ASSETS = Path(__file__).resolve().parent / "assets"
UNUM_BLUE, UNUM_DOT, SIGMOID_RED = "#0B4F9C", "#6F8FB2", "#E3232C"

STATUS = {"SUBMITTED": ("Submitted", "grey"), "PENDING_APPROVAL": ("Pending approval", "amber"),
          "APPROVED": ("Approved", "blue"), "REJECTED": ("Rejected", "red"), "PR_OPEN": ("PR open", "violet"),
          "PR_FAILED": ("PR failed", "red"), "MERGED": ("Merged", "violet"), "LIVE": ("Live", "green"),
          "PUBLISH_FAILED": ("Publish failed", "red"), "PENDING": ("Pending", "amber"),
          "AUTO_APPROVED": ("Auto-approved", "teal"), "SUCCESS": ("Success", "green"),
          "SUCCESS_WITH_DLQ": ("Success · DLQ", "amber"), "FAILED_SCHEMA": ("Schema failed", "red"),
          "FAILED_DQ": ("DQ failed", "red"), "FAILED_GUARD": ("Guard blocked", "red"), "FAILED": ("Failed", "red"),
          "EXTRACTED": ("Extracted", "amber"), "STARTED": ("Running", "blue"), "LOADING": ("Loading", "blue"),
          "OPEN": ("Open", "violet")}
JOURNEY = [("SUBMITTED", "Submitted"), ("PENDING_APPROVAL", "Approval"), ("APPROVED", "Approved"),
           ("PR_OPEN", "Pull request"), ("MERGED", "Merged"), ("LIVE", "Live")]

CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, [class*="css"], .stMarkdown, .stText, button, input, textarea, select {{
  font-family: 'Inter', system-ui, -apple-system, Segoe UI, sans-serif !important; }}
#MainMenu, footer, [data-testid="stToolbar"], [data-testid="stDecoration"] {{ display: none !important; }}
header[data-testid="stHeader"] {{ background: transparent; height: 0; }}
.stApp {{ background: #F4F6FA; }}
.block-container {{ padding-top: 1.2rem; padding-bottom: 3rem; max-width: 1400px; }}
section[data-testid="stSidebar"] {{ background: #FFFFFF; border-right: 1px solid #E3E8EF; }}
section[data-testid="stSidebar"] .block-container {{ padding-top: 1rem; }}

.brandbar {{ display:flex; align-items:center; justify-content:space-between; background:#FFFFFF;
  border:1px solid #E3E8EF; border-radius:12px; padding:14px 22px; margin-bottom:18px;
  box-shadow:0 1px 2px rgba(16,24,40,.04); border-top:4px solid {UNUM_BLUE}; }}
.brandbar .left {{ display:flex; align-items:center; gap:18px; }}
.brandbar .divider {{ width:1px; height:34px; background:#E3E8EF; }}
.brandbar .product {{ font-weight:700; font-size:17px; color:#0F1B2D; letter-spacing:-.01em; }}
.brandbar .product small {{ display:block; font-weight:500; font-size:12px; color:#5B6B82; letter-spacing:0; }}
.brandbar .right {{ display:flex; align-items:center; gap:10px; color:#5B6B82; font-size:12px; }}
.brandbar img.unum {{ height:30px; }} .brandbar img.sigmoid {{ height:40px; }}
.wordmark-unum {{ font-weight:800; font-size:28px; color:{UNUM_BLUE}; letter-spacing:-.02em; }}
.wordmark-sigmoid {{ font-weight:700; font-size:14px; color:{SIGMOID_RED}; letter-spacing:.18em; }}

.pagehead h1 {{ font-size:24px; font-weight:700; color:#0F1B2D; margin:0; letter-spacing:-.01em; }}
.pagehead p {{ color:#5B6B82; margin:4px 0 16px 0; font-size:14px; }}
.crumb {{ font-size:12px; color:{UNUM_BLUE}; font-weight:600; text-transform:uppercase; letter-spacing:.06em; }}

div[data-testid="stVerticalBlockBorderWrapper"] {{ background:#FFFFFF; border-color:#E3E8EF !important;
  border-radius:12px !important; box-shadow:0 1px 2px rgba(16,24,40,.04); }}
.kpi {{ background:#FFFFFF; border:1px solid #E3E8EF; border-radius:12px; padding:16px 18px; }}
.kpi .label {{ font-size:12px; color:#5B6B82; font-weight:600; text-transform:uppercase; letter-spacing:.05em; }}
.kpi .value {{ font-size:28px; font-weight:700; color:#0F1B2D; margin-top:4px; }}
.kpi.accent {{ border-left:4px solid {UNUM_BLUE}; }}

.pill {{ display:inline-block; padding:2px 10px; border-radius:999px; font-size:12px; font-weight:600;
  border:1px solid transparent; white-space:nowrap; }}
.pill.grey {{ background:#F1F3F7; color:#475467; border-color:#E3E8EF; }}
.pill.amber {{ background:#FFF6E5; color:#9A5B00; border-color:#FBDCA4; }}
.pill.blue {{ background:#EAF1FB; color:{UNUM_BLUE}; border-color:#C9DAF2; }}
.pill.violet {{ background:#F2EEFC; color:#5B3CC4; border-color:#DDD3F7; }}
.pill.green {{ background:#E8F6EE; color:#137A3F; border-color:#BFE6CE; }}
.pill.teal {{ background:#E6F6F6; color:#0E7470; border-color:#BCE6E4; }}
.pill.red {{ background:#FDECEC; color:#B42318; border-color:#F8C9C6; }}

.stepper {{ display:flex; gap:0; margin:6px 0 18px 0; }}
.step {{ flex:1; text-align:center; position:relative; font-size:12px; color:#98A2B3; font-weight:600; }}
.step .dot {{ width:26px; height:26px; border-radius:50%; margin:0 auto 6px; display:flex; align-items:center;
  justify-content:center; background:#FFFFFF; border:2px solid #D0D5DD; color:#98A2B3; font-size:12px; }}
.step.done .dot {{ background:{UNUM_BLUE}; border-color:{UNUM_BLUE}; color:#fff; }}
.step.done {{ color:#0F1B2D; }}
.step.current .dot {{ border-color:{UNUM_BLUE}; color:{UNUM_BLUE}; box-shadow:0 0 0 4px #EAF1FB; }}
.step.current {{ color:{UNUM_BLUE}; }}
.step.bad .dot {{ background:#B42318; border-color:#B42318; color:#fff; }}
.step:not(:last-child)::after {{ content:''; position:absolute; top:13px; left:calc(50% + 16px);
  width:calc(100% - 32px); height:2px; background:#E3E8EF; }}
.step.done:not(:last-child)::after {{ background:{UNUM_BLUE}; }}

.section-title {{ font-size:15px; font-weight:700; color:#0F1B2D; margin:2px 0 10px 0; }}
.muted {{ color:#5B6B82; font-size:13px; }}
.kv {{ font-size:13px; color:#344054; line-height:1.7; }} .kv b {{ color:#0F1B2D; font-weight:600; }}
.rolechip {{ display:inline-block; padding:4px 10px; border-radius:6px; font-size:12px; font-weight:700;
  background:#EAF1FB; color:{UNUM_BLUE}; }}
.stButton > button[kind="primary"] {{ background:{UNUM_BLUE}; border-color:{UNUM_BLUE}; }}
.stButton > button[kind="primary"]:hover {{ background:#093F7D; border-color:#093F7D; }}
.stTabs [data-baseweb="tab-list"] {{ gap:4px; }}
.stTabs [aria-selected="true"] {{ color:{UNUM_BLUE} !important; }}
</style>
"""


@st.cache_resource
def boot():
    state.init()
    repo.repo()
    navalink.seed()
    scheduler.start()
    return True


def _img(name, cls, fallback):
    for ext in ("png", "jpg", "jpeg", "svg", "webp"):
        p = ASSETS / f"{name}.{ext}"
        if p.exists():
            mime = "svg+xml" if ext == "svg" else ext.replace("jpg", "jpeg")
            return f'<img class="{cls}" src="data:image/{mime};base64,{base64.b64encode(p.read_bytes()).decode()}"/>'
    return fallback


def shell():
    st.markdown(CSS, unsafe_allow_html=True)
    unum = _img("unum", "unum", '<span class="wordmark-unum">unum</span>')
    sigmoid = _img("sigmoid", "sigmoid", '<span class="wordmark-sigmoid">SIGMOID</span>')
    st.markdown(f"""<div class="brandbar"><div class="left">{unum}<div class="divider"></div>
      <div class="product">Data Ingestion Onboarding Portal<small>Common Ingestion Framework · FINEOS · Navalink · Workday</small></div></div>
      <div class="right">Delivered by&nbsp;{sigmoid}</div></div>""", unsafe_allow_html=True)


def head(crumb, title, subtitle=""):
    st.markdown(f'<div class="pagehead"><div class="crumb">{crumb}</div><h1>{title}</h1><p>{subtitle}</p></div>',
                unsafe_allow_html=True)


def pill(status):
    label, color = STATUS.get(status, (status.replace("_", " ").title(), "grey"))
    return f'<span class="pill {color}">{label}</span>'


def kpis(items):
    cols = st.columns(len(items))
    for c, (label, value) in zip(cols, items):
        c.markdown(f'<div class="kpi accent"><div class="label">{label}</div><div class="value">{value}</div></div>',
                   unsafe_allow_html=True)


def stepper(labels, current, failed=False):
    html = '<div class="stepper">'
    for i, label in enumerate(labels):
        cls = "done" if i < current else ("bad" if failed and i == current else "current" if i == current else "")
        mark = "✓" if i < current else ("!" if failed and i == current else i + 1)
        html += f'<div class="step {cls}"><div class="dot">{mark}</div>{label}</div>'
    st.markdown(html + "</div>", unsafe_allow_html=True)


def journey(status):
    keys = [k for k, _ in JOURNEY]
    failed = status in ("REJECTED", "PR_FAILED", "PUBLISH_FAILED")
    idx = {"REJECTED": 1, "PR_FAILED": 3, "PUBLISH_FAILED": 5}.get(status, keys.index(status) if status in keys else 0)
    stepper([l for _, l in JOURNEY], idx + (0 if failed else 1) if status == "LIVE" else idx, failed)


def section(title):
    st.markdown(f'<div class="section-title">{title}</div>', unsafe_allow_html=True)


def goto(page, role=None, **session):
    """Navigate to another page (optionally switching persona) on the next run."""
    if role:
        st.session_state.role, st.session_state.force_role = role, True
    st.session_state.update(session)
    st.session_state.goto = page
    st.rerun()
