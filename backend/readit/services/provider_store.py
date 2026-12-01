"""Read and write provider settings: API keys, base URLs and enabled flags (LLM-4)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from readit.config import Settings
from readit.db.models import ProviderCredential
from readit.llm.providers import PROVIDERS, ProviderSpec, get_spec
from readit.security import crypto


@dataclass(frozen=True)
class ProviderConfig:
    spec: ProviderSpec
    api_key: str | None
    base_url: str
    custom_base_url: bool
    enabled: bool
    key_source: str | None  # "settings" | "env" | None


class ProviderStore:
    def __init__(self, session: AsyncSession, settings: Settings):
        self.session = session
        self.settings = settings

    def _default_base_url(self, spec: ProviderSpec) -> str:
        if spec.name == "ollama":
            return self.settings.ollama_base_url
        return spec.default_base_url

    async def get(self, name: str, *, allow_fake: bool = False) -> ProviderConfig:
        spec = get_spec(name, allow_fake=allow_fake)
        row = await self.session.get(ProviderCredential, name)

        key: str | None = None
        key_source: str | None = None
        if row is not None and row.api_key_enc:
            key, key_source = crypto.decrypt(row.api_key_enc), "settings"
        elif env_key := self.settings.env_api_key(name):
            key, key_source = env_key, "env"

        base_url = (row.base_url if row and row.base_url else None) or self._default_base_url(spec)
        custom = bool(row and row.base_url)

        enabled = row.enabled if row is not None else spec.is_local or bool(key)
        if spec.needs_key and not key:
            enabled = False

        return ProviderConfig(spec, key, base_url, custom, enabled, key_source)

    async def all(self) -> list[ProviderConfig]:
        return [await self.get(name) for name in PROVIDERS]

    async def update(
        self,
        name: str,
        *,
        api_key: str | None = None,
        clear_key: bool = False,
        base_url: str | None = None,
        enabled: bool | None = None,
    ) -> ProviderConfig:
        get_spec(name)  # validates the name
        row = await self.session.get(ProviderCredential, name)
        if row is None:
            current = await self.get(name)
            row = ProviderCredential(provider=name, enabled=current.enabled)
            self.session.add(row)

        if clear_key:
            row.api_key_enc = None
        elif api_key:
            row.api_key_enc = crypto.encrypt(api_key.strip())
            if enabled is None:
                row.enabled = True
        if base_url is not None:
            row.base_url = base_url.strip() or None
        if enabled is not None:
            row.enabled = enabled

        await self.session.commit()
        return await self.get(name)
