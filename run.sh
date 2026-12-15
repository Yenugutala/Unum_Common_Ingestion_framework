#!/usr/bin/env bash
# Starts the mock FINEOS/Workday API and the onboarding portal. Use --reset to wipe all demo state.
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3.11 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
[ -f .env ] || cp .env.example .env
[ "$1" == "--reset" ] && rm -rf runtime && echo "Demo state reset."
.venv/bin/uvicorn main:app --app-dir mock_api --port 8000 --log-level warning &
API_PID=$!
trap 'kill $API_PID 2>/dev/null' EXIT
.venv/bin/streamlit run portal/Home.py --server.headless true --browser.gatherUsageStats false
