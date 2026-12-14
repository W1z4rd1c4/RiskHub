"""Every Dependabot update entry holds version updates for at least 7 days.

The policy is stated in docs/development/README.md (Dependency maintenance).
GitHub applies `cooldown` to version updates only, so security updates are not
delayed. Only the documented keys are accepted, and `include`/`exclude` are
refused because either one would exempt dependencies from the hold.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
DEPENDABOT_CONFIG = REPO_ROOT / ".github" / "dependabot.yml"
MINIMUM_COOLDOWN_DAYS = 7
_DAY_KEYS = {"default-days", "semver-major-days", "semver-minor-days", "semver-patch-days"}


def _cooldown_problems(config_text: str) -> list[str]:
    config = yaml.safe_load(config_text)
    updates = config.get("updates") if isinstance(config, dict) else None
    if not isinstance(updates, list) or not updates:
        return ["dependabot.yml has no update entries"]
    problems: list[str] = []
    for index, entry in enumerate(updates):
        name = f"updates[{index}] ({entry.get('package-ecosystem')})"
        cooldown = entry.get("cooldown")
        if not isinstance(cooldown, dict):
            problems.append(f"{name}: no cooldown block")
            continue
        unknown = set(cooldown) - _DAY_KEYS
        if unknown:
            problems.append(f"{name}: cooldown keys {sorted(unknown)} are not allowed")
        if "default-days" not in cooldown:
            problems.append(f"{name}: cooldown has no default-days")
        for key in sorted(_DAY_KEYS & set(cooldown)):
            days = cooldown[key]
            if isinstance(days, bool) or not isinstance(days, int) or days < MINIMUM_COOLDOWN_DAYS:
                problems.append(f"{name}: cooldown {key}={days!r} is below {MINIMUM_COOLDOWN_DAYS}")
    return problems


def test_every_dependabot_update_entry_holds_releases_for_seven_days() -> None:
    assert _cooldown_problems(DEPENDABOT_CONFIG.read_text(encoding="utf-8")) == []


_SEVEN_DAYS = "    cooldown:\n      default-days: 7\n"


@pytest.mark.parametrize(
    ("old", "new", "count"),
    [
        (_SEVEN_DAYS, "", 1),
        (_SEVEN_DAYS, "", -1),
        ("      default-days: 7\n", "      default-days: 3\n", 1),
        ("      default-days: 7\n", '      default-days: "7"\n', 1),
        ("      default-days: 7\n", "      semver-patch-days: 7\n", 1),
        ("      default-days: 7\n", "      default-days: 7\n      semver-major-days: 1\n", 1),
        ("      default-days: 7\n", '      default-days: 7\n      exclude:\n        - "*"\n', 1),
        ("      default-days: 7\n", '      default-days: 7\n      include:\n        - "react"\n', 1),
    ],
    ids=[
        "one-entry-without-cooldown",
        "no-cooldown-anywhere",
        "three-days",
        "days-as-string",
        "no-default-days",
        "short-semver-major",
        "exclude-everything",
        "include-only-one",
    ],
)
def test_cooldown_check_rejects_seeded_violations(old: str, new: str, count: int) -> None:
    text = DEPENDABOT_CONFIG.read_text(encoding="utf-8")
    assert old in text
    assert _cooldown_problems(text.replace(old, new, count)) != []


def test_cooldown_check_rejects_a_new_entry_without_cooldown() -> None:
    text = DEPENDABOT_CONFIG.read_text(encoding="utf-8")
    text += (
        '  - package-ecosystem: "docker-compose"\n'
        '    directory: "/"\n'
        "    schedule:\n"
        '      interval: "monthly"\n'
    )
    assert _cooldown_problems(text) != []
