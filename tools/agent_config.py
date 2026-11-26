"""tools/agent_config.py - typed, validated view of config/agent.yaml.

One place that turns the YAML into dataclasses and refuses unsafe values with a
single readable line (core.config.ConfigError). Guest-facing sends are locked to
`draft` in this release (handoff contract section 12.9).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from core.config import ConfigError, Settings

AGENT_CODE = "groups"
AGENT_SLUG = "inbox-groups-ai"
AGENT_VERSION = "0.1.0"
QUOTE_CODE = "GRP"

INTAKE_MODES = ("auto", "handoff", "imap")


@dataclass
class Mailbox:
    name: str = ""
    address: str = ""
    env_prefix: str = ""


@dataclass
class GroupParams:
    min_rooms: int = 5
    max_auto_rooms: int = 40
    max_share_of_available: float = 0.30
    release_days: int = 21
    attrition_pct: float = 10.0
    option_days: int = 7
    extract_confidence: float = 0.80
    guests_per_room_default: float = 2.0
    default_room_type: str = "double"


@dataclass
class AgentConfig:
    intake_mode: str = "auto"
    gate_confidence: float = 0.80
    handoff: dict = field(default_factory=dict)
    mailboxes: list[Mailbox] = field(default_factory=list)
    ota_domains: list[str] = field(default_factory=list)
    groups: GroupParams = field(default_factory=GroupParams)
    reply_autonomy: str = "draft"

    def handoff_get(self, key: str, default):
        value = self.handoff.get(key, default)
        return default if value in (None, "") else value


def _num(raw: dict, key: str, default, cast):
    value = raw.get(key, default)
    try:
        return cast(value)
    except (TypeError, ValueError):
        raise ConfigError(f"config/agent.yaml: {key} must be a number (got {value!r})") from None


def load_agent_config(settings: Settings) -> AgentConfig:
    """Read and validate. Raises ConfigError with one readable line."""
    get = settings.agent_get
    autonomy = str(get("autonomy.reply_email", "draft") or "draft").lower()
    if autonomy != "draft":
        raise ConfigError(
            f"autonomy.reply_email is '{autonomy}': every guest email stays a draft in this "
            f"release. Set autonomy.reply_email: draft in config/agent.yaml.")
    mode = str(get("intake.mode", "auto") or "auto").lower()
    if mode not in INTAKE_MODES:
        raise ConfigError(f"intake.mode must be one of {', '.join(INTAKE_MODES)} (got '{mode}')")
    raw = get("groups", {}) or {}
    if not isinstance(raw, dict):
        raise ConfigError("config/agent.yaml: groups must be a mapping")
    d = GroupParams()
    params = GroupParams(
        min_rooms=_num(raw, "min_rooms", d.min_rooms, int),
        max_auto_rooms=_num(raw, "max_auto_rooms", d.max_auto_rooms, int),
        max_share_of_available=_num(raw, "max_share_of_available", d.max_share_of_available, float),
        release_days=_num(raw, "release_days", d.release_days, int),
        attrition_pct=_num(raw, "attrition_pct", d.attrition_pct, float),
        option_days=_num(raw, "option_days", d.option_days, int),
        extract_confidence=_num(raw, "extract_confidence", d.extract_confidence, float),
        guests_per_room_default=_num(raw, "guests_per_room_default", d.guests_per_room_default, float),
        default_room_type=str(raw.get("default_room_type") or d.default_room_type),
    )
    if params.min_rooms < 1 or params.max_auto_rooms < params.min_rooms:
        raise ConfigError("groups.min_rooms must be 1 or more and not above groups.max_auto_rooms")
    if not 0 < params.max_share_of_available <= 1:
        raise ConfigError("groups.max_share_of_available must be between 0 and 1")
    boxes = []
    for entry in get("mailboxes", []) or []:
        if not isinstance(entry, dict) or not entry.get("address"):
            raise ConfigError("each entry under mailboxes: needs name, address and env_prefix")
        boxes.append(Mailbox(str(entry.get("name") or entry["address"]), str(entry["address"]),
                             str(entry.get("env_prefix") or "")))
    if not boxes and settings.hotel.email:
        boxes.append(Mailbox("reservations", settings.hotel.email, ""))
    ota = [str(x).lower() for x in (get("ota.sender_domains", []) or [])]
    handoff = get("handoff", {}) or {}
    return AgentConfig(intake_mode=mode,
                       gate_confidence=_num({"g": get("intake.gate_confidence", 0.8)}, "g", 0.8, float),
                       handoff=dict(handoff), mailboxes=boxes, ota_domains=ota, groups=params,
                       reply_autonomy=autonomy)
