"""Administrative source lifecycle, immutable settings and captured source views."""

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Protocol, TypeVar, cast, runtime_checkable

import anyio

from eaief.kernel.canonical import digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    DeliveryFailed,
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    StorageConflict,
    StorageIntegrity,
)
from eaief.kernel.plugins import Plugin, discover_plugins
from eaief.kernel.refs import Ref
from eaief.kernel.secrets import SecretProvider
from eaief.kernel.source_errors import SourceRefused, SourceRule, reject_authority
from eaief.model import (
    AuthorityScope,
    Event,
    JsonObject,
    Lease,
    PolicyDecision,
    PolicyRequest,
    RevisionNotice,
    Snapshot,
    Source,
    SourceCapabilities,
    SourcePage,
    SourceRecord,
    StateChange,
)
from eaief.model.governance import AdapterManifest
from eaief.model.information import Classification
from eaief.model.policy import INACTIVE, epoch, policy_decision
from eaief.model.port_types import RecordRefusal, RefusalReason
from eaief.model.state_machines import SourceState, transition
from eaief.ports import BlobStore, SecurityUnit, SourceConnector, transaction
from eaief.ports.source_manifest import ManifestEntry, byte_address
from eaief.ports.source_runtime import SourceBinding, check_locator
from eaief.ports.source_storage import source_data
from eaief.services.policy import Enforcement
from eaief.services.policy.enforcement import GovernedWrite, active_address

from .archive import StoredArchive, require_lease
from .documents import IntakeRules
from .objects import reachable
from .settings import load_options, save_settings


@runtime_checkable
class _BlobProvider(Protocol):
    @property
    def blobs(self) -> BlobStore: ...


Result = TypeVar("Result")


async def _observed(operation: Awaitable[Result]) -> Result:
    """Detach third-party diagnostics from caller-visible errors, preserving safe failure classes."""
    error: Exception
    try:
        return await operation
    except SourceRefused as exc:
        error = SourceRefused(exc.rule)
    except StorageConflict:
        error = StorageConflict("The source changed before publication.")
    except StorageIntegrity:
        error = StorageIntegrity("The archived observation failed verification.")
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


class Sources:
    """Register, configure, validate and operate sources through the policy enforcement service."""

    def __init__(
        self,
        policy: Enforcement,
        providers: Mapping[str, SecretProvider],
        *,
        plugins: Mapping[str, Plugin] | None = None,
        blobs: BlobStore | None = None,
    ) -> None:
        self.policy = policy
        self.providers = dict(providers)
        self.plugins = dict(plugins) if plugins is not None else discover_plugins("eaief.sources")
        if blobs is None:
            if not isinstance(policy.store, _BlobProvider):
                raise ConfigurationError("Supply a tenant-scoped blob store for source captures.")
            blobs = policy.store.blobs
        self.archive = StoredArchive(policy.store, blobs)

    def _factory(self, record: Registration) -> Callable[[SourceBinding], SourceConnector]:
        config = record.configuration.unpack()
        IntakeRules.read(config.pop("ingestion", {}))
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
        self, ctx: RequestContext, record: Registration, archive: StoredArchive | None = None
    ) -> AsyncIterator[SourceConnector]:
        factory = self._factory(record)
        binding = SourceBinding(
            source_ref(record.source),
            self.policy.clock,
            archive or self.archive,
            record.secrets,
            self.providers,
            manifests=archive or self.archive,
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
        data = await source_data(unit)
        settings = await data.get("source_settings", target.id, str(target.revision))
        if settings is None:
            raise MissingRecord("Source configuration unavailable.")
        refs = settings.unpack().get("secrets")
        if not isinstance(refs, dict) or not all(isinstance(v, str) for v in refs.values()):
            raise InvalidValue("Invalid stored source credential references.")
        return Registration(
            source, await load_options(data, target.id, settings), cast(dict[str, str], refs)
        )

    async def read(self, context: RequestContext, target: Ref) -> Registration:
        """Read an exact registered revision after an ordinary source.read decision."""
        await self.policy.enforce(context, "source.read", target)
        async with transaction(self.policy.store, context, False) as unit:
            record = await self._read(unit, target)
            options = record.configuration.unpack()
            settings = await (await source_data(unit)).get(
                "source_settings", target.id, str(target.revision)
            )
            records = options.get("records")
            if settings is None or "memory_inputs" not in settings.unpack():
                return record
            if not isinstance(records, dict):
                raise StorageIntegrity(
                    "Memory inputs disagree with their registered configuration."
                )
            # A withdrawn memory input leaves the historical registration; the others stay.
            options["records"] = {
                locator: value
                for locator, value in records.items()
                if await reachable(unit, target, locator, registration=target.revision)
            }
            return Registration(record.source, JsonObject(options), record.secrets)

    async def check_locator(
        self, ctx: RequestContext, target: Ref, locator: str, *, verify: bool
    ) -> tuple[Ref, str]:
        """Authorize a captured locator under current settings and any live ACL obligation."""
        head, decision = await self.check_locator_access(ctx, target, locator, verify=verify)
        return head, decision.policy_epoch

    async def check_locator_access(
        self, ctx: RequestContext, target: Ref, locator: str, *, verify: bool
    ) -> tuple[Ref, PolicyDecision]:
        """Return the exact source-read decision that admitted this locator."""
        from eaief.services.catalog.witnesses import audience

        decision = await self.policy.enforce(
            ctx, "source.read", target, supported=frozenset({"verify_acl"})
        )
        async with transaction(self.policy.store, ctx, False) as unit:
            state = await (await source_data(unit)).get("source_settings", target.id, "current")
            current = state.unpack() if state else {}
            revision = current.get("revision")
            if type(revision) is not int or current.get("state") not in ("active", "degraded"):
                raise MissingRecord("Source unavailable.")
            head = Ref("source", target.id, revision, ctx.tenant)
            record = await self._read(unit, head)
            view = await audience(unit, ctx, decision.policy_epoch)
        if (
            verify or "verify_acl" in decision.obligations
        ) and "verify_acl" in record.source.capabilities.operations:
            with anyio.fail_after(self.policy.timeout):
                async with self._connector(view.caller, record) as adapter:
                    if await _observed(adapter.verify_acl(view.caller, locator)) is not True:
                        raise PolicyDenied()
        return head, decision

    @staticmethod
    async def locator_current(unit: SecurityUnit, head: Ref) -> bool:
        """Fence the source configuration and lifecycle in the publishing transaction."""
        state = await (await source_data(unit)).get("source_settings", head.id, "current")
        current = state.unpack() if state else {}
        return current.get("revision") == head.revision and current.get("state") in (
            "active",
            "degraded",
        )

    async def current(self, ctx: RequestContext, target: Ref) -> Ref:
        """Resolve the current lifecycle revision with an ordinary source.read decision."""
        await self.policy.enforce(ctx, "source.read", target)
        async with transaction(self.policy.store, ctx, False) as unit:
            row = await (await source_data(unit)).get("source_settings", target.id, "current")
            revision = row.unpack().get("revision") if row else None
            if target.kind != "source" or type(revision) is not int:
                raise MissingRecord("Source revision unavailable.")
            return Ref("source", target.id, revision, ctx.tenant)

    async def _observe(
        self,
        ctx: RequestContext,
        target: Ref,
        operation: Callable[[SourceConnector], Awaitable[Result]],
        archived: Callable[[], Awaitable[Result]] | None = None,
        guard: Callable[[SecurityUnit, Result | None], Awaitable[Result | None]] | None = None,
    ) -> Result:
        await self.policy.enforce(ctx, "source.read", target)
        async with transaction(self.policy.store, ctx, False) as unit:
            state = await (await source_data(unit)).get("source_settings", target.id, "current")
            current = state.unpack() if state else {}
            revision = current.get("revision")
            if (
                target.kind != "source"
                or target.tenant != ctx.tenant
                or type(revision) is not int
                or target.revision > revision
            ):
                raise MissingRecord("Source revision unavailable.")
            retained = current.get("state") in ("suspended", "revoked")
            archived_read = archived is not None and (
                retained or current.get("archived_fetch") is True
            )
            if not (retained and archived_read) and (
                current.get("state") not in ("active", "degraded")
                or (not archived_read and revision != target.revision)
            ):
                raise StorageConflict("The source is no longer active at this revision.")
            if guard is not None:
                await guard(unit, None)
            record = None if archived_read else await self._read(unit, target)
        try:
            if record is None:
                assert archived is not None
                result = await archived()
            else:
                async with self._connector(ctx, record) as connector:
                    result = await _observed(operation(connector))
                    reject_authority(result)
        except SourceRefused as failure:
            await self._refusal(ctx, target, "source.read", failure.rule)
            raise
        async with transaction(self.policy.store, ctx, False) as unit:
            if record is not None:
                await self.archive._active(unit, target)
            if guard is not None:
                # A second look at delivery: a withdrawal recorded during the read still counts.
                delivered = await guard(unit, result)
                assert delivered is not None
                result = delivered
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

        def scope() -> None:
            try:
                check_locator(locator)
            except InvalidValue:
                raise SourceRefused(SourceRule.LOCATOR) from None
            if (
                snapshot.tenant != ctx.tenant
                or snapshot.kind != "other_registered"
                or snapshot.revision != 1
            ):
                raise SourceRefused(SourceRule.IDENTITY)

        async def read(adapter: SourceConnector) -> SourceRecord:
            scope()
            record = await adapter.fetch(ctx, snapshot, locator)
            self._check_record(record, snapshot, target)
            if record.locator != locator:
                raise SourceRefused(SourceRule.IDENTITY)
            return record

        async def retained() -> SourceRecord:
            scope()
            entry = await self.archive.entry(ctx, target, snapshot, locator)
            return await entry.record(ctx, snapshot, self.archive.blobs)

        async def guard(unit: SecurityUnit, record: SourceRecord | None) -> SourceRecord | None:
            if not await reachable(unit, target, locator, snapshot=snapshot):
                raise MissingRecord("Locator unavailable in this snapshot.")
            return record

        return await self._observe(ctx, target, read, retained, guard)

    @staticmethod
    def _check_record(record: SourceRecord, snapshot: Ref, source: Ref) -> None:
        reject_authority(record)
        if type(record) is not SourceRecord:
            raise SourceRefused(SourceRule.IDENTITY)
        try:
            SourceRecord.model_validate(dict(record))
        except InvalidValue:
            raise SourceRefused(SourceRule.IDENTITY) from None
        if (
            record.snapshot != snapshot
            or record.tenant not in (None, snapshot.tenant)
            or (
                record.source is not None
                and (record.source.id != source.id or record.source.tenant != source.tenant)
            )
        ):
            raise SourceRefused(SourceRule.IDENTITY)
        try:
            check_locator(record.locator)
        except InvalidValue:
            raise SourceRefused(SourceRule.LOCATOR) from None

    @staticmethod
    def check_manifest_record(record: SourceRecord, entry: ManifestEntry, source: Ref) -> None:
        """Require the captured metadata and exact octets for an ingestion or live record."""
        metadata = entry.metadata.unpack()
        if (
            record.media_type != entry.media_type
            or record.refusal != entry.refusal
            or (record.source is not None and record.source != source)
            or (
                "classification" in metadata and metadata["classification"] != record.classification
            )
            or ("acl" in metadata and metadata["acl"] != list(record.acl))
        ):
            raise SourceRefused(SourceRule.IDENTITY)
        if entry.refusal is None:
            try:
                raw = record.raw_bytes(entry.size or 0)
            except InvalidValue:
                raise SourceRefused(SourceRule.IDENTITY) from None
            if len(raw) != entry.size or byte_address(raw) != entry.content_digest:
                raise SourceRefused(SourceRule.IDENTITY)

    async def discover(
        self, ctx: RequestContext, target: Ref, snapshot: Ref, cursor: str | None, limit: int
    ) -> SourcePage:
        """Deliver a governed page, withholding and auditing individual invalid port assertions."""

        async def read(adapter: SourceConnector) -> SourcePage:
            if (
                snapshot.tenant != ctx.tenant
                or snapshot.kind != "other_registered"
                or snapshot.revision != 1
            ):
                raise SourceRefused(SourceRule.IDENTITY)
            page = await adapter.discover(ctx, snapshot, cursor, limit)
            reject_authority(page)
            if type(page) is not SourcePage or len(page.records) > limit:
                raise SourceRefused(SourceRule.IDENTITY)
            records = []
            for index, record in enumerate(page.records):
                try:
                    self._check_record(record, snapshot, target)
                except SourceRefused as failure:
                    await self._refusal(ctx, target, "source.read", failure.rule)
                    reason: RefusalReason = (
                        "authority_assignment"
                        if failure.rule == SourceRule.AUTHORITY
                        else "invalid_identity"
                    )
                    try:
                        key = getattr(record, "locator", "")
                        check_locator(key)
                    except InvalidValue:
                        key = f"~refused/port/{index}"
                        reason = "invalid_locator"
                    records.append(
                        SourceRecord(
                            locator=key,
                            snapshot=snapshot,
                            media_type="application/octet-stream",
                            acl=(),
                            content="",
                            refusal=RecordRefusal(reason=reason),
                        )
                    )
                else:
                    records.append(record)
            return SourcePage(records=tuple(records), next_cursor=page.next_cursor)

        async def guard(unit: SecurityUnit, page: SourcePage | None) -> SourcePage | None:
            # A suppressed record is left out, not replaced: the page may be shorter than its limit.
            if page is None:
                return None
            kept = [
                r
                for r in page.records
                if r.refusal is not None
                or await reachable(unit, target, r.locator, snapshot=snapshot)
            ]
            return SourcePage(records=tuple(kept), next_cursor=page.next_cursor)

        return await self._observe(ctx, target, read, guard=guard)

    async def _refusal(
        self, ctx: RequestContext, target: Ref, action: str, rule: SourceRule
    ) -> None:
        async with transaction(self.policy.store, ctx) as unit:
            await self._record_refusal(unit, ctx, target, action, rule)

    async def _record_refusal(
        self, unit: SecurityUnit, ctx: RequestContext, target: Ref, action: str, rule: SourceRule
    ) -> None:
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
        operation: GovernedWrite,
    ) -> Ref:
        try:
            outcome = await self.policy.change_governed(ctx, action, target, arguments, operation)
        except SourceRefused as refusal:
            await self._refusal(ctx, target, action, refusal.rule)
            raise
        rev = outcome.unpack().get("revision")
        if type(rev) is not int:
            raise InvalidValue("Invalid stored source revision.")
        return Ref("source", target.id, rev, ctx.tenant)

    async def _save(
        self,
        ctx: RequestContext,
        unit: SecurityUnit,
        decision: PolicyDecision,
        record: Registration,
        previous: Source | None,
    ) -> JsonObject:
        source = record.source
        ref = source_ref(source)
        await (await unit.repository(Source)).append(source, previous.revision if previous else 0)
        data = await source_data(unit)
        await data.put(
            "source_settings",
            ref.id,
            str(ref.revision),
            await save_settings(
                data, ref.id, source.connector, record.configuration, record.secrets
            ),
        )
        await data.put(
            "source_settings",
            ref.id,
            "current",
            JsonObject(
                {
                    "revision": ref.revision,
                    "state": source.state.value,
                    "archived_fetch": getattr(
                        self.plugins[source.connector].factory, "archived_fetch", False
                    )
                    is True,
                }
            ),
        )
        name = "discovered"
        change: StateChange | RevisionNotice = RevisionNotice(
            kind="revision", record=ref, evidence=(), reason="Source registered or configured."
        )
        if previous and previous.state != source.state:
            if source.state == SourceState.REVOKED:
                from eaief.services.knowledge.footing import lose
                from eaief.services.knowledge.records import Writer

                writer = Writer(self.policy, ctx, unit, decision, self.policy.clock.now())
                await lose(writer, ref, "revoked")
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

        async def apply(unit: SecurityUnit, decision: PolicyDecision) -> JsonObject:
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
            return await self._save(ctx, unit, decision, record, None)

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
        lease: Lease | None = None,
    ) -> Ref:
        async def apply(unit: SecurityUnit, decision: PolicyDecision) -> JsonObject:
            if lease is not None:
                await require_lease(unit, lease)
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
                ctx,
                unit,
                decision,
                Registration(Source.model_validate(fields), options, refs),
                old.source,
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
