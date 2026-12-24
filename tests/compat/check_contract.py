"""Checks that every action still accepts what existing repositories pass to it.

Existing repositories call these actions at @main, so an input, default or output that changes
here changes their pipelines at once. contract.json is the interface they rely on.

Allowed: new actions, new optional inputs, new outputs.
Not allowed: removing or renaming an action, input or output, changing a default, or making an
input required.

Usage:
  python check_contract.py            compare the actions with contract.json
  python check_contract.py --update   rewrite contract.json, when a change is intended
"""
import json
import pathlib
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
CONTRACT = pathlib.Path(__file__).with_name("contract.json")


def as_text(value):
    # GitHub passes every input as text, so the default true and the default 'true' are the same.
    if isinstance(value, bool):
        return str(value).lower()
    return None if value is None else str(value)


def is_required(spec):
    # GitHub does not enforce "required", but a required input without a default needs a value.
    return as_text(spec.get("required")) == "true" and spec.get("default") is None


def read_actions(root=ROOT):
    actions = {}
    for path in sorted(root.glob("*/*.yml")):
        if path.name.lower() != "action.yml":
            continue
        action = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
        actions[path.parent.name] = {
            "inputs": {
                name: {"required": is_required(spec or {}), "default": as_text((spec or {}).get("default"))}
                for name, spec in (action.get("inputs") or {}).items()
            },
            "outputs": sorted(action.get("outputs") or {}),
        }
    return actions


def compare(contract, actions):
    problems = []
    for name, old in contract.items():
        new = actions.get(name)
        if new is None:
            problems.append(f"{name}: the action is missing")
            continue
        for key, spec in old["inputs"].items():
            if key not in new["inputs"]:
                problems.append(f"{name}: input '{key}' is missing")
                continue
            now = new["inputs"][key]
            if now["default"] != spec["default"]:
                problems.append(f"{name}: default of '{key}' changed from {spec['default']!r} to {now['default']!r}")
            if now["required"] and not spec["required"]:
                problems.append(f"{name}: input '{key}' is now required")
        for key, spec in new["inputs"].items():
            if key not in old["inputs"] and spec["required"]:
                problems.append(f"{name}: new input '{key}' must be optional")
        for key in old["outputs"]:
            if key not in new["outputs"]:
                problems.append(f"{name}: output '{key}' is missing")
    return problems


def main():
    actions = read_actions()
    if "--update" in sys.argv[1:]:
        CONTRACT.write_text(json.dumps(actions, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote the interface of {len(actions)} actions to {CONTRACT.name}")
        return 0
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    problems = compare(contract, actions)
    for problem in problems:
        print(f"::error::{problem}")
    print(f"Checked {len(contract)} actions, {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
