"""Versioned prompt registry. Each prompt file is `<name>_v<N>.txt`; the registry records its version and a
SHA-256 prefix so every trace shows exactly which prompt text produced a model call."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from string import Template

_NAME = re.compile(r"^(?P<name>[a-z_]+)_v(?P<ver>\d+)\.txt$")


@dataclass(frozen=True)
class Prompt:
    name: str
    version: str
    sha256: str
    template: str

    def render(self, **values: str) -> str:
        return Template(self.template).substitute(**values)

    @property
    def ref(self) -> str:
        return f"{self.name}_v{self.version}#{self.sha256[:12]}"


class PromptRegistry:
    def __init__(self, prompts_dir: Path) -> None:
        self.prompts: dict[str, Prompt] = {}
        for path in sorted(prompts_dir.glob("*.txt")):
            m = _NAME.match(path.name)
            if not m:
                continue
            text = path.read_text(encoding="utf-8")
            prompt = Prompt(m.group("name"), m.group("ver"), hashlib.sha256(text.encode()).hexdigest(), text)
            current = self.prompts.get(prompt.name)
            if current is None or int(prompt.version) > int(current.version):
                self.prompts[prompt.name] = prompt  # highest version wins

    def get(self, name: str) -> Prompt:
        return self.prompts[name]

    def versions(self) -> dict[str, str]:
        return {name: p.ref for name, p in sorted(self.prompts.items())}
