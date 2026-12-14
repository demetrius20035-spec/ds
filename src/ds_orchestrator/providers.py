from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

BUILTIN_FILE = Path(__file__).with_name("providers.yaml")


@dataclass
class ProviderSpec:
    """Everything that depends on a particular chat site's markup."""

    name: str
    url: str
    login_url_markers: list[str] = field(default_factory=list)
    composer: list[str] = field(default_factory=lambda: ["textarea"])
    send_button: list[str] = field(default_factory=list)
    answer: list[str] = field(default_factory=lambda: ["[class*='markdown']"])
    exclude_within: list[str] = field(default_factory=list)
    stop_button: list[str] = field(default_factory=list)
    continue_button_text: list[str] = field(default_factory=list)
    completion_url: str = ""
    error_patterns: list[str] = field(default_factory=list)
    code_lang: list[str] = field(default_factory=list)
    skip: list[str] = field(default_factory=list)
    copy_button: str = ""
    message_container: str = ""

    @classmethod
    def from_dict(cls, name: str, data: dict[str, Any]) -> ProviderSpec:
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"Провайдер {name}: неизвестные поля {sorted(unknown)}")
        clean = {k: ([] if v is None and k != "url" else v) for k, v in data.items()}
        for key, value in list(clean.items()):
            if isinstance(value, str) and key not in {
                "url", "completion_url", "copy_button", "message_container", "name"
            }:
                clean[key] = [value]
        clean.setdefault("name", name)
        if "url" not in clean:
            raise ValueError(f"Провайдер {name}: нет поля url")
        return cls(**clean)


def _read_yaml(path: Path) -> dict[str, dict[str, Any]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path}: ожидается словарь провайдеров")
    return data


def load_providers(user_file: Path | None = None, root: Path | None = None) -> dict[str, dict]:
    """Built-in providers.yaml, overlaid by ./providers.yaml and/or DS_PROVIDERS_FILE."""
    merged = _read_yaml(BUILTIN_FILE)
    candidates = []
    if root is not None:
        candidates.append(root / "providers.yaml")
    if user_file is not None:
        candidates.append(user_file)
    for path in candidates:
        if path.is_file():
            for name, override in _read_yaml(path).items():
                base = dict(merged.get(name, {}))
                base.update(override or {})
                merged[name] = base
    return merged


def get_provider(
    name_or_spec: str | dict | ProviderSpec,
    user_file: Path | None = None,
    root: Path | None = None,
) -> ProviderSpec:
    if isinstance(name_or_spec, ProviderSpec):
        return name_or_spec
    if isinstance(name_or_spec, dict):
        return ProviderSpec.from_dict(name_or_spec.get("name", "custom"), name_or_spec)
    providers = load_providers(user_file, root)
    if name_or_spec not in providers:
        raise KeyError(
            f"Неизвестный провайдер '{name_or_spec}'. Доступны: {', '.join(sorted(providers))}"
        )
    return ProviderSpec.from_dict(name_or_spec, providers[name_or_spec])
