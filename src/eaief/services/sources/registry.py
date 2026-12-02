"""Administrative source lifecycle, immutable settings and captured source views."""

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TypeVar, cast

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    DeliveryFailed,
    InvalidValue,
    MissingRecord,
    StorageConflict,
)
from eaief.kernel.plugins import Plugin, discover_plugins
from eaief.kernel.refs import Ref
from eaief.kernel.secrets import SecretProvider, SecretReference
from eaief.kernel.source_errors import SourceRefused, SourceRule, reject_authority
from eaief.model import (
    AuthorityScope,
    Event,
    JsonObject,
    PolicyRequest,
    RevisionNotice,
    Snapshot,
    Source,
    SourceCapabilities,
    SourceRecord,
    StateChange,
)
from eaief.model.governance import AdapterManifest
from eaief.model.information import Classification
from eaief.model.policy import INACTIVE, epoch, policy_decision
from eaief.model.state_machines import SourceState, transition
from eaief.ports import SecurityStore, SecurityUnit, SourceConnector, transaction
from eaief.ports.source_runtime import SourceBinding, check_locator
from eaief.ports.source_storage import SourceData, source_data
from eaief.services.policy import Enforcement
from eaief.services.policy.enforcement import active_address

Result = TypeVar("Result")


async def _observed(operation: Awaitable[Result]) -> Result:
    """Detach third-party diagnostics from caller-visible errors, preserving safe failure classes."""
    error: Exception
    try:
        return await operation
    except SourceRefused as exc:
        error = SourceRefused(exc.rule)
    except DeliveryFailed:
        error = DeliveryFailed("Source transport unavailable.")
    except MissingRecord:
        error = MissingRecord("Source record unavailable.")
    except Exception:
        error = InvalidValue("The source could not confirm the requested operation.")
    raise error


@dataclass(frozen=True)
class Registration:
    """A governed source revision and its public configuration and credential references."""

    source: Source
    configuration: JsonObject = field(repr=False)
    secrets: Mapping[str, str] = field(repr=False)


def source_ref(source: Source) -> Ref:
    return Ref("source", source.id, source.revision, source.tenant)


def _settings(config: JsonObject, secrets: Mapping[str, str]) -> JsonObject:
    for ref in secrets.values():
        SecretReference.parse(ref)
    return JsonObject({"configuration": config.unpack(), "secrets": dict(secrets)})


class StoredArchive:
    """Read and publish source-private captures with the current source revision fenced."""

    def __init__(self, store: SecurityStore) -> None:
        self.store = store

    async def _active(self, unit: SecurityUnit, ref: Ref) -> SourceData:
        data = await source_data(unit)
        current = await data.get("source_settings", ref.id, "current")
        if (
            not current
            or current.unpack().get("revision") != ref.revision
            or current.unpack().get("state") not in ("active", "degraded")
        ):
            raise StorageConflict("The source is no longer active at this revision.")
        return data

    async def load(self, context: RequestContext, source: Ref, key: str) -> JsonObject | None:
        if source.tenant != context.tenant:
            raise InvalidValue("The source belongs to a different tenant.")
        async with transaction(self.store, context, False) as unit:
            data = await self._active(unit, source)
            if key == "latest":
                index = await data.get("source_views", source.id, "latest")
                if index is None:
                    return None
                key = str(index.unpack()["snapshot"])
            return await data.get("source_views", source.id, key)

    async def publish(
        self, context: RequestContext, source: Ref, snapshot: Snapshot, document: JsonObject
    ) -> None:
        if (
            source.tenant != context.tenant
            or snapshot.source != source
            or snapshot.tenant != context.tenant
        ):
            raise InvalidValue("Snapshot source mismatch.")
        async with transaction(self.store, context) as unit:
            data = await self._active(unit, source)
            prior = await data.get("source_views", source.id, snapshot.id)
            if prior is not None and prior != document:
                raise StorageConflict("A captured snapshot cannot be replaced.")
            await data.put("source_views", source.id, snapshot.id, document)
            await data.put(
                "source_views", source.id, "latest", JsonObject({"snapshot": snapshot.id})
            )


class Sources:
    """Register, configure, validate and operate sources through the policy enforcement service."""

    def __init__(
        self,
        policy: Enforcement,
        providers: Mapping[str, SecretProvider],
        *,
        plugins: Mapping[str, Plugin] | None = None,
    ) -> None:
        self.policy = policy
        self.providers = dict(providers)
        self.plugins = dict(plugins) if plugins is not None else discover_plugins("eaief.sources")
        self.archive = StoredArchive(policy.store)

    def _factory(self, record: Registration) -> Callable[[SourceBinding], SourceConnector]:
        config = record.configuration.unpack()
        pending = list(config.items())
        while pending:
            key, value = pending.pop()
            if key.lower().replace("-", "_") in (
                "password",
                "passwd",
                "access_token",
                "api_key",
                "authorization",
                "client_secret",
                "connection_string",
            ):
                raise ConfigurationError("Supply source credentials by reference.")
            if isinstance(value, dict):
                pending.extend(value.items())
            elif isinstance(value, list):
                pending.extend(
                    (k, v) for child in value if isinstance(child, dict) for k, v in child.items()
                )
        try:
            factory = self.plugins[record.source.connector].factory(config)
            if callable(factory):
                return cast(Callable[[SourceBinding], SourceConnector], factory)
        except Exception:
            pass
        raise ConfigurationError("The source connector could not be configured.")

    @asynccontextmanager
    async def _connector(
        self, ctx: RequestContext, record: Registration
    ) -> AsyncIterator[SourceConnector]:
        factory = self._factory(record)
        binding = SourceBinding(
            source_ref(record.source),
            self.policy.clock,
            self.archive,
            record.secrets,
            self.providers,
        )
        try:
            adapter = factory(binding)
        except Exception:
            pass
        else:
            try:
                yield adapter
            finally:
                await _observed(adapter.close(ctx))
            return
        raise ConfigurationError("The source connector could not be opened.")

    async def _read(self, unit: SecurityUnit, target: Ref) -> Registration:
        source = await (await unit.repository(Source)).get(target)
        settings = await (await source_data(unit)).get(
            "source_settings", target.id, str(target.revision)
        )
        if settings is None:
            raise MissingRecord("Source configuration unavailable.")
        fields = settings.unpack()
        config, refs = fields["configuration"], fields["secrets"]
        if (
            not isinstance(config, dict)
            or not isinstance(refs, dict)
            or not all(isinstance(v, str) for v in refs.values())
        ):
            raise InvalidValue("Invalid stored source configuration.")
        return Registration(source, JsonObject(config), cast(dict[str, str], refs))

    async def read(self, context: RequestContext, target: Ref) -> Registration:
        """Read an exact registered revision after an ordinary source.read decision."""
        await self.policy.enforce(context, "source.read", target)
        async with transaction(self.policy.store, context, False) as unit:
            return await self._read(unit, target)

    async def _observe(
        self,
        ctx: RequestContext,
        target: Ref,
        operation: Callable[[SourceConnector], Awaitable[Result]],
    ) -> Result:
        record = await self.read(ctx, target)
        async with transaction(self.policy.store, ctx, False) as unit:
            await self.archive._active(unit, target)
        try:
            async with self._connector(ctx, record) as connector:
                result = await _observed(operation(connector))
                reject_authority(result)
        except SourceRefused as failure:
            await self._refusal(ctx, target, "source.read", failure.rule)
            raise
        async with transaction(self.policy.store, ctx, False) as unit:
            await self.archive._active(unit, target)
        return result

    async def snapshot(self, ctx: RequestContext, target: Ref) -> Snapshot:
        """Capture the current active source under source.read and verify its identity."""

        async def capture(adapter: SourceConnector) -> Snapshot:
            snap = await adapter.snapshot(ctx)
            if type(snap) is not Snapshot or snap.source != target or snap.tenant != ctx.tenant:
                raise SourceRefused(SourceRule.IDENTITY)
            return snap

        return await self._observe(ctx, target, capture)

    async def fetch(
        self, ctx: RequestContext, target: Ref, snapshot: Ref, locator: str
    ) -> SourceRecord:
        """Fetch an exact locator from an active source without exposing a connector's control methods."""

        async def read(adapter: SourceConnector) -> SourceRecord:
            try:
                check_locator(locator)
            except InvalidValue:
                raise SourceRefused(SourceRule.LOCATOR) from None
            if snapshot.tenant != ctx.tenant or snapshot.kind != "other_registered":
                raise SourceRefused(SourceRule.IDENTITY)
            record = await adapter.fetch(ctx, snapshot, locator)
            reject_authority(record)
            if (
                type(record) is not SourceRecord
                or record.snapshot != snapshot
                or record.locator != locator
            ):
                raise SourceRefused(SourceRule.IDENTITY)
            return record

        return await self._observe(ctx, target, read)

    async def _refusal(
        self, ctx: RequestContext, target: Ref, action: str, rule: SourceRule
    ) -> None:
        async with transaction(self.policy.store, ctx) as unit:
            state = await unit.security()
            decision = policy_decision(
                self.policy.clock,
                self.policy.ids,
                ctx,
                PolicyRequest(action=action, resource=target, attributes=JsonObject({})),
                await active_address(state) or epoch(INACTIVE),
                "deny",
                (rule.value,),
            )
            await self.policy.record(unit, ctx, decision, None, ("Source observation refused.",))

    async def _change(
        self,
        ctx: RequestContext,
        target: Ref,
        action: str,
        arguments: JsonObject,
        operation: Callable[[SecurityUnit], Awaitable[JsonObject]],
    ) -> Ref:
        try:
            outcome = await self.policy.change(ctx, action, target, arguments, operation)
        except SourceRefused as refusal:
            await self._refusal(ctx, target, action, refusal.rule)
            raise
        rev = outcome.unpack().get("revision")
        if type(rev) is not int:
            raise InvalidValue("Invalid stored source revision.")
        return Ref("source", target.id, rev, ctx.tenant)

    async def _save(
        self, ctx: RequestContext, unit: SecurityUnit, record: Registration, previous: Source | None
    ) -> JsonObject:
        source = record.source
        ref = source_ref(source)
        await (await unit.repository(Source)).append(source, previous.revision if previous else 0)
        data = await source_data(unit)
        await data.put(
            "source_settings",
            ref.id,
            str(ref.revision),
            _settings(record.configuration, record.secrets),
        )
        await data.put(
            "source_settings",
            ref.id,
            "current",
            JsonObject({"revision": ref.revision, "state": source.state.value}),
        )
        name = "discovered"
        change: StateChange | RevisionNotice = RevisionNotice(
            kind="revision", record=ref, evidence=(), reason="Source registered or configured."
        )
        if previous and previous.state != source.state:
            name = previous.state.value + "_to_" + source.state.value
            change = StateChange(
                kind="transition",
                previous=previous.state.value,
                current=source.state.value,
                reason="Source lifecycle change.",
            )
        now = self.policy.clock.now()
        await (await unit.outbox()).append(
            Event(
                id=self.policy.ids.new("evt"),
                tenant=ctx.tenant,
                revision=1,
                createdat=now,
                createdby=ctx.principal,
                time=now,
                subject=ref.id,
                source="urn:eaief:sources",
                type="eaief.source." + name + ".v1",
                data=change,
            )
        )
        return JsonObject({"source": ref.id, "revision": ref.revision, "state": source.state.value})

    async def register(
        self,
        ctx: RequestContext,
        target: Ref,
        connector: str,
        configuration: JsonObject,
        secrets: Mapping[str, str],
        authority: AuthorityScope,
        ceiling: Classification,
    ) -> Ref:
        """Register public settings and named credential references under an administrative permit."""

        async def apply(unit: SecurityUnit) -> JsonObject:
            if target.kind != "source" or target.revision != 1:
                raise InvalidValue("Register the first revision of a source.")
            source = Source(
                id=target.id,
                tenant=ctx.tenant,
                revision=1,
                created_by=ctx.principal,
                created_at=self.policy.clock.now(),
                connector=connector,
                authority=authority,
                classification_ceiling=ceiling,
                secret_refs=tuple(secrets.values()),
                configuration_ref=Ref(
                    "other_registered", "cfg_" + target.id.partition("_")[2], 1, ctx.tenant
                ),
                capabilities=SourceCapabilities(operations=(), consistency="unversioned"),
                state=SourceState.REGISTERED,
            )
            record = Registration(source, configuration, secrets)
            self._factory(record)
            return await self._save(ctx, unit, record, None)

        args = JsonObject(
            {
                "connector": connector,
                "settings": digest({"public": configuration.unpack(), "refs": dict(secrets)}),
                "authority": authority.model_dump(mode="json"),
                "ceiling": ceiling,
            }
        )
        return await self._change(ctx, target, "admin.source.register", args, apply)

    async def _update(
        self,
        ctx: RequestContext,
        target: Ref,
        action: str,
        arguments: JsonObject,
        *,
        configuration: JsonObject | None = None,
        secrets: Mapping[str, str] | None = None,
        authority: AuthorityScope | None = None,
        ceiling: Classification | None = None,
        state: SourceState | None = None,
    ) -> Ref:
        async def apply(unit: SecurityUnit) -> JsonObject:
            old = await self._read(unit, target)
            current = await (await source_data(unit)).get("source_settings", target.id, "current")
            if (
                not current
                or current.unpack()["revision"] != target.revision
                or old.source.state == SourceState.REVOKED
            ):
                raise StorageConflict("The source revision is stale or revoked.")
            options = configuration if configuration is not None else old.configuration
            refs = secrets if secrets is not None else old.secrets
            revision = target.revision + 1
            fields = old.source.model_dump(exclude={"digest"}) | {
                "created_at": self.policy.clock.now(),
                "created_by": ctx.principal,
                "revision": revision,
                "secret_refs": tuple(refs.values()),
                "authority": authority or old.source.authority,
                "classification_ceiling": ceiling or old.source.classification_ceiling,
                "configuration_ref": Ref(
                    "other_registered", "cfg_" + target.id.partition("_")[2], revision, ctx.tenant
                ),
            }
            if state is not None:
                transition("source", old.source.state.value, state.value)
                fields["state"] = state
            registration = Registration(old.source, options, refs)
            if configuration is not None:
                self._factory(registration)
            if state in (SourceState.VALIDATED, SourceState.ACTIVE, SourceState.REVOKED):
                async with self._connector(ctx, registration) as connector:
                    if state == SourceState.REVOKED:
                        await _observed(connector.revoke(ctx, target))
                    else:
                        manifest = await _observed(connector.describe(ctx))
                        reject_authority(manifest)
                        caps = await _observed(connector.capabilities(ctx))
                        reject_authority(caps)
                        if (
                            type(manifest) is not AdapterManifest
                            or manifest.name != old.source.connector
                            or manifest.port != "SourceConnector"
                            or type(caps) is not SourceCapabilities
                        ):
                            raise InvalidValue("Invalid source declaration.")
                        if (await _observed(connector.probe(ctx))).status != "healthy":
                            raise InvalidValue("Unhealthy source.")
                        fields["capabilities"] = caps
            return await self._save(
                ctx, unit, Registration(Source.model_validate(fields), options, refs), old.source
            )

        return await self._change(ctx, target, action, arguments, apply)

    async def configure(
        self,
        ctx: RequestContext,
        target: Ref,
        configuration: JsonObject,
        secrets: Mapping[str, str],
    ) -> Ref:
        """Replace validated public options and reference names, preserving assigned authority."""
        return await self._update(
            ctx,
            target,
            "admin.source.configure",
            JsonObject(
                {"settings": digest({"public": configuration.unpack(), "refs": dict(secrets)})}
            ),
            configuration=configuration,
            secrets=secrets,
        )

    async def assign(
        self, ctx: RequestContext, target: Ref, authority: AuthorityScope, ceiling: Classification
    ) -> Ref:
        """Change the administrative authority assignment and ceiling."""
        return await self._update(
            ctx,
            target,
            "admin.source.authority",
            JsonObject({"authority": authority.model_dump(mode="json"), "ceiling": ceiling}),
            authority=authority,
            ceiling=ceiling,
        )

    async def transition(self, ctx: RequestContext, target: Ref, state: SourceState) -> Ref:
        """Advance a legal lifecycle edge; validate capabilities or revoke the connector at the corresponding edge."""
        return await self._update(
            ctx,
            target,
            "admin.source." + state.value,
            JsonObject({"state": state.value}),
            state=state,
        )
