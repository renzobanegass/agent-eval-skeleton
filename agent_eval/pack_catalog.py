"""Metadata for the repository's fixture packs."""

from dataclasses import dataclass
from pathlib import Path

import yaml

from agent_eval.fixtures import FixtureError
from agent_eval.protocol import CARD_KINDS


@dataclass(frozen=True)
class PackMetadata:
    """What an agent needs to exercise a pack's fixtures."""

    name: str
    domain: str
    capabilities: tuple[str, ...]
    required_tools: tuple[str, ...]
    required_cards: tuple[str, ...]
    needs_network: bool
    fixture_count: int
    version: int


def _label(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and value == value.strip()
        and value.isprintable()
        and "|" not in value
    )


def load_pack_metadata(path: Path) -> PackMetadata:
    """Read and validate one pack.yaml file."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (UnicodeError, yaml.YAMLError) as exc:
        raise FixtureError(f"{path}: invalid YAML: {exc}") from exc
    keys = {
        "domain",
        "capabilities",
        "required_tools",
        "required_cards",
        "needs_network",
        "fixture_count",
        "version",
    }
    if not isinstance(raw, dict) or set(raw) != keys:
        raise FixtureError(f"{path}: expected exactly these keys: {', '.join(sorted(keys))}")

    def labels(key: str) -> tuple[str, ...]:
        values = raw[key]
        if not isinstance(values, list) or not all(_label(value) for value in values):
            raise FixtureError(f"{path}: {key} must be a list of non-empty single-line strings")
        if len(set(values)) != len(values):
            raise FixtureError(f"{path}: {key} must not contain duplicates")
        return tuple(values)

    def positive_int(key: str) -> int:
        value = raw[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise FixtureError(f"{path}: {key} must be a positive integer")
        return value

    domain = raw["domain"]
    if not _label(domain):
        raise FixtureError(f"{path}: domain must be a non-empty single-line string")
    capabilities = labels("capabilities")
    if not capabilities:
        raise FixtureError(f"{path}: capabilities must not be empty")
    cards = labels("required_cards")
    if set(cards) - set(CARD_KINDS):
        raise FixtureError(f"{path}: required_cards must use card kinds from {', '.join(CARD_KINDS)}")
    needs_network = raw["needs_network"]
    if not isinstance(needs_network, bool):
        raise FixtureError(f"{path}: needs_network must be a boolean")
    return PackMetadata(
        path.parent.name,
        domain,
        capabilities,
        labels("required_tools"),
        cards,
        needs_network,
        positive_int("fixture_count"),
        positive_int("version"),
    )


def render_pack_catalog(packs: list[PackMetadata]) -> str:
    """Render the Markdown catalog shared by the CLI and docs."""
    lines = [
        "| Pack | Domain | Capabilities | Required tools | Required cards |"
        " Needs network | Fixtures | Version |",
        "| --- | --- | --- | --- | --- | --- | ---: | ---: |",
    ]
    for pack in sorted(packs, key=lambda item: item.name):
        cells = (
            f"`{pack.name}`",
            pack.domain,
            ", ".join(pack.capabilities),
            ", ".join(f"`{tool}`" for tool in pack.required_tools) or "—",
            ", ".join(f"`{card}`" for card in pack.required_cards) or "—",
            "yes" if pack.needs_network else "no",
            str(pack.fixture_count),
            str(pack.version),
        )
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)
