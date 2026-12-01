"""Execute a currently authorized QueryPlan on a registered local SQLite or DuckDB source."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import subprocess

METRIC = {
    "metric": "productivity.v2", "months": ["2026-10", "2026-11"],
    "calendar": "source Gregorian day (timezone-free date)", "unit": "work units per production hour",
    "grain": "employee-day then calendar month and team", "dimension_matches": 1,
    "denominator": "production hours", "environment": "SIM-A", "source": "F11/input_v1/pilot",
    "test_version": "signed-p08+keyed-v1",
}
ASSETS = ("work_fact", "time_fact", "employee_dim")
PYTHON_PIN = "d718435b892db4ad5b547d12fec61be7baa7faf7a58d857ea58053be24c7a000"


@dataclass(frozen=True)
class LocalSource:
    tenant: str
    actor: str
    source_role: str
    domain: str
    dialect: str
    database: Path
    watermark: str


class SemanticQueries:
    def __init__(self, planner, verified, native_python, sources):
        self.planner = planner
        self.verified = Path(verified).resolve()
        self.python = Path(native_python).resolve()
        if sha256(self.python.read_bytes()).hexdigest() != PYTHON_PIN:
            raise ValueError("Unqualified query runtime")
        self.sources = {}
        for source in sources:
            key = (source.tenant, source.actor, source.domain, source.dialect)
            if key in self.sources:
                raise ValueError("Ambiguous source binding")
            self.sources[key] = source

    def execute(self, reference):
        packet = self.planner.reopen(reference)
        if packet["kind"] != "query":
            return self._gap("query plan required")
        plan = packet["plan"]
        fields = plan["parameter_values"]
        scope = plan["scope"]
        domains = scope["domains"]
        tenant = reference["tenant"]
        if len(domains) != 1:
            return self._gap("unqualified domain")
        with self.planner.contexts.catalog.registry._session() as (_, session):
            actor = session[1]
            binding = (session[0], actor, domains[0], plan["dialect"])
            source = self.sources.get(binding)
        if (source is None or tenant != source.tenant or fields.get("role") != source.source_role
            or source.source_role not in {"sim-a-reader", "sim-a-validator"}):
            return self._gap("source or delegated actor unavailable")
        if (scope["environment"] != "SIM" or scope["purpose"] != "analysis" or plan["environment"] != "SIM"
            or plan["read_only"] is not True or plan["joins"] or plan["filters"]
            or plan["grain"] != METRIC["grain"] or plan["dialect"] not in {"sqlite","duckdb"}):
            return self._gap("unsupported semantics or dialect")
        if set(fields) != {*METRIC, "role", "cutoff", "watermark"}:
            return self._gap("missing or extra semantic parameter")
        for field, value in METRIC.items():
            if type(fields[field]) is not type(value) or fields[field] != value:
                return self._gap("unregistered " + field)
        if (type(fields["cutoff"]) is not int or not 1 <= fields["cutoff"] <= 20
            or fields["watermark"] != source.watermark):
            return self._gap("cutoff or watermark not registered")
        def asset(kind, name):
            return dict(tenant=tenant,kind=kind,id=name,revision=1)
        if (plan["asset_refs"] != [asset("source", name) for name in ASSETS]
            or plan["metric_refs"] != [asset("information",METRIC["metric"])]):
            return self._gap("source asset or metric revision mismatch")
        if not Path(source.database).is_file():
            return self._gap("registered physical source unavailable")
        request = dict(inputs=str(self.verified),database=str(Path(source.database).resolve()),dialect=source.dialect,
                       cutoff=fields["cutoff"],months=fields["months"],watermark=source.watermark,role=source.source_role,
                       max_rows=plan["max_rows"],timeout_ms=plan["timeout_ms"])
        try:
            worker = subprocess.run([str(self.python), "-I", "-B", "-X", "utf8", str(Path(__file__).with_name("native.py"))],
                                    input=json.dumps(request).encode(),capture_output=True,
                                    timeout=plan["timeout_ms"]/1000 + 3,check=True)
        except (OSError, subprocess.SubprocessError):
            return self._gap("query worker did not attest completion", executed=None)
        result = json.loads(worker.stdout)
        # A revoked plan must never deliver rows read while the worker was running.
        if self.planner.reopen(reference)["digest"] != packet["digest"] or self.sources.get(binding) != source:
            raise PermissionError("Plan changed during query")
        return dict(result,plan_digest=packet["digest"],plan_ref=reference,test_version=fields["test_version"])

    @staticmethod
    def _gap(reason, executed=0):
        return dict(status="gap",reason=reason,executed=executed,rows=[])
