"""Where the advisor's files live.

APP  = the program: code, web pages, tools, and the shipped data/ and config.yaml.
ROOT = the working folder: data/ (events.sqlite grows with every rebuild), config.yaml, runs/
       (targets, reports). Same as APP in a checkout; the desktop app (gm/desktop.py, Milestone 10)
       sets GM_HOME to a per-user folder, since the install folder is replaced on every update.
"""
from __future__ import annotations

import os
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
ROOT = Path(os.environ["GM_HOME"]).resolve() if os.environ.get("GM_HOME") else APP
