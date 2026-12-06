"""Bring an installed config.yaml up to date with the one a new version ships.

The installed app keeps the user's config.yaml in GM_HOME (gm/desktop.py), so tuning shipped with
an update would never reach it. Next to it, `config.shipped.yaml` records the shipped file it came
from. On start (`upgrade`):

* no config.yaml yet: copy the shipped one;
* the shipped file didn't change since last time: nothing to do;
* config.yaml is still the old shipped file (the user never edited it): replace it with the new
  one, comments included;
* the user edited it: a three-way merge of the parsed files. A value the user changed is kept;
  everything else takes the new shipped value (new keys added, removed keys dropped). The user's
  file is kept as `config.yaml.bak` first. The merged file loses the comments;
* installs from before 0.11.3 have no `config.shipped.yaml`, so it can't be told whether the file
  was edited: it is kept as `config.yaml.before-update` and the shipped one replaces it.

Every step returns a line for gm-advisor.log. Only yaml and the standard library here: this runs
before GM_HOME is in place for gm.paths.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import yaml

BASE = "config.shipped.yaml"
BACKUP = "config.yaml.bak"
OLD_BACKUP = "config.yaml.before-update"
_MISSING = object()


def _text(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()


def merge3(base, mine, new):
    """Three-way merge of parsed YAML: the user's change wins, anything they left alone follows
    the new shipped value."""
    if mine == base:
        return new
    if not (isinstance(base, dict) and isinstance(mine, dict) and isinstance(new, dict)):
        return mine
    out = {}
    for k, nv in new.items():
        if k in mine:
            out[k] = merge3(base.get(k, _MISSING), mine[k], nv)
        elif k not in base:
            out[k] = nv                         # new in this version
        # else: the user removed it: keep it removed
    for k, mv in mine.items():
        if k in new:
            continue
        if k in base and base[k] == mv:
            continue                            # removed from the shipped file, never edited
        out[k] = mv                             # the user's own key
    return out


def upgrade(shipped: Path, home: Path) -> str:
    mine, base = home / "config.yaml", home / BASE
    if not mine.exists():
        shutil.copy2(shipped, mine)
        shutil.copy2(shipped, base)
        return "config.yaml: copied the shipped one"
    if base.exists() and _text(base) == _text(shipped):
        return ""
    if _text(mine) == _text(shipped):
        shutil.copy2(shipped, base)
        return ""
    if not base.exists():
        shutil.copy2(mine, home / OLD_BACKUP)
        shutil.copy2(shipped, mine)
        shutil.copy2(shipped, base)
        return f"config.yaml: replaced by this version's (the old one is kept as {OLD_BACKUP})"
    if _text(mine) == _text(base):
        shutil.copy2(shipped, mine)
        shutil.copy2(shipped, base)
        return "config.yaml: updated to this version's"
    load = lambda p: yaml.safe_load(p.read_text(encoding="utf-8-sig")) or {}  # noqa: E731
    merged = merge3(load(base), load(mine), load(shipped))
    shutil.copy2(mine, home / BACKUP)
    tmp = mine.with_suffix(".yaml.tmp")
    tmp.write_text("# gm-advisor configuration, merged with an update: your changes kept, the rest\n"
                   "# updated. Your previous file is config.yaml.bak; the shipped one, with its\n"
                   "# comments, is config.shipped.yaml.\n"
                   + yaml.safe_dump(merged, sort_keys=False, allow_unicode=True), encoding="utf-8")
    tmp.replace(mine)
    shutil.copy2(shipped, base)
    return f"config.yaml: merged this version's changes, your edits kept (previous file: {BACKUP})"
