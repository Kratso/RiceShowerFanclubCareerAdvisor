"""The app's version: shown in the panel, written into the feedback logs, stamped on the
installer by packaging/build.ps1 and used as the GitHub release tag (v<VERSION>)."""

VERSION = "0.17.0"
APP_NAME = "Rice Shower Advisor"
# Preserve the existing install and data directories across the rename.
LEGACY_NAME = "GM Advisor"
# Tester builds send finished careers' reports to REPORT_URL (gm/reporting.py). Set TESTER_BUILD to
# False to ship a release that never sends. An empty REPORT_URL also sends nothing.
TESTER_BUILD = True
REPORT_URL = "https://reports.pibardos.party"        # the deployed receiver (receiver/README.md)
