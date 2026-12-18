"""Each built verb's declared result, read by importing its noun's `api` in the repo's Python.

The planner's one probe that runs code: `surface update` lists a `result-form` item from
it. The rules it reads by live in `lib/shared/_result_form.py`, which this loads into the
repo's process by path, as `check_surface` does.

Complexity: O(n) in the api modules asked, one process for all of them.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from lib.shared._python import repo_python
from lib.shared._result_form import FORM, RETURNS
from lib.shared._root import package_root

# Each api module's `VERBS`, and what each verb's function declares it returns.
_VERBS_PROBE = r"""
import importlib, importlib.util, json, sys
asked = json.loads(sys.stdin.read())

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

returns = load("_racecar_returns", asked["returns"])
form = load("_racecar_result_form", asked["form"])
out = {}
for api in asked["apis"]:
    try:
        module = importlib.import_module(api)
    except Exception as exc:
        out[api] = {"error": "%s: %s" % (type(exc).__name__, exc)}
        continue
    # No `VERBS` dict is the noun's own break (`name-missing`, `not-literal`), not this one.
    verbs = getattr(module, "VERBS", None)
    verbs = verbs if isinstance(verbs, dict) else {}
    out[api] = {"verbs": {verb: form.declared(fn, returns.json_schema)
                          for verb, fn in verbs.items()}}
print(json.dumps(out))
"""


def verb_results(root: Path, apis: list[str]) -> dict[str, dict[str, Any]]:
    """Each api module's verbs and what each declares it returns, read in the repo's Python.

    Each module answers `{"verbs": {verb: declared}}`, empty when it binds no `VERBS` dict,
    or `{"error": why}` when it cannot be imported. A probe that fails as a whole answers
    `{"error": why}` for every module asked.
    """
    if not apis:
        return {}
    # Reading writes nothing: no bytecode lands in the repo the planner reads.
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        p for p in (str(package_root(root)), env.get("PYTHONPATH", "")) if p
    )
    asked = {"returns": str(RETURNS), "form": str(FORM), "apis": apis}
    try:
        done = subprocess.run(
            [repo_python(root), "-c", _VERBS_PROBE],
            input=json.dumps(asked),
            capture_output=True,
            text=True,
            cwd=root,
            env=env,
            check=False,
            timeout=120,
        )
    except subprocess.TimeoutExpired as exc:
        return {api: {"error": f"the probe hung past 120s ({exc})"} for api in apis}
    try:
        answer: dict[str, dict[str, Any]] = json.loads(done.stdout)
    except json.JSONDecodeError:
        why = done.stderr.strip()[-300:] or f"unreadable answer: {done.stdout[:200]!r}"
        return {api: {"error": why} for api in apis}
    return answer
