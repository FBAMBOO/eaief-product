"""Local bounded scheduler with a closed, read-only probe vocabulary and atomic reserves."""
from dataclasses import asdict
from threading import Lock

UNITS = ("calls","tokens","cost","bytes","duration")


def amounts(**kwargs):
    return dict.fromkeys(UNITS,0) | kwargs


class Wallet:
    def __init__(self, allocation):
        if set(allocation)!=set(UNITS) or any(type(n) is not int or n<0 for n in allocation.values()):
            raise ValueError("invalid_allocation")
        self.limit = allocation.copy()
        self.used = amounts()
        self.entries = {}
        self.lock = Lock()

    def reserve(self, key, bounds):
        with self.lock:
            if key in self.entries:
                return "repeat"
            if set(bounds)!=set(UNITS) or any(type(n) is not int or n<0 for n in bounds.values()) or bounds["calls"]<1:
                return "bound_unavailable"
            if any(self.used[u]+bounds[u]>self.limit[u] for u in UNITS):
                return "budget"
            for u in UNITS:
                self.used[u] += bounds[u]
            self.entries[key] = dict(reserved=bounds.copy(),state="reserved")
            return "reserved"

    def settle(self, key, observed):
        with self.lock:
            entry = self.entries[key]
            if entry["state"]!="reserved":
                raise ValueError("already_settled")
            if observed is None:
                entry["state"] = "unknown_held"
                return
            if set(observed)!=set(UNITS) or any(type(v) is not int or not 0<=v<=entry["reserved"][k] for k,v in observed.items()):
                raise ValueError("requires_enforceable_bound")
            for u in UNITS:
                self.used[u] -= entry["reserved"][u]-observed[u]
            entry.update(state="settled",observed=observed.copy())


class ProbeSource:
    """Represents one synthetic source. Empty effect log is independently observable."""
    def __init__(self):
        self.reads = []
        self.business_effects = []
        self.validated_observations = {}

    def read(self, row, binding, current_epoch):
        if (binding.stage!="G1" or row["op"]!="discover" or row["permit"]!="permit" or
            binding.epoch!=current_epoch or row["tenant"]!=binding.tenant or row["scope"]!=binding.scope
            or row["source"] not in {"catalog-A","rules-A"} or not set(row["fields"])<={"metadata","version"}):
            return None
        self.reads.append(dict(source=row["source"],fields=row["fields"],snapshot=binding.snapshot))
        return set(self.validated_observations.get((row["source"],binding.snapshot,row["query"]),()))


def run_loop(binding, candidates, gaps, wallet, source, *, current_epoch, start=0, deadline=10,
             max_rounds=4, no_progress=2, previous=None, signal=None):
    """A checkpoint includes the exact outstanding obligations; each new run consults the wallet."""
    ticks, rounds, idle = start, 0, 0
    unresolved = set(gaps)
    if previous and previous["binding"]!=asdict(binding):
        raise ValueError("checkpoint_requires_new_binding_and_reevaluation")
    if previous:
        unresolved = set(previous["unresolved"])
        rounds, idle = previous["rounds"],previous["idle"]
        ticks = max(ticks,previous["ticks"])
    queue = sorted(candidates,key=lambda c:(-len(unresolved & set(c["targets"])), -c["risk_reduction"],c["bounds"]["cost"],c["bounds"]["duration"]))
    def finish(reason):
        return dict(reason=reason,rounds=rounds,idle=idle,ticks=ticks,unresolved=sorted(unresolved),
                    binding=asdict(binding),outcome="blocked" if unresolved or reason!="satisfied" else "probe_complete")
    while True:
        if signal in {"cancel","security_event","risk_increased","needs_human"}:
            return finish(signal)
        if binding.epoch!=current_epoch:
            return finish("revoked")
        if not unresolved:
            return finish("satisfied")
        if ticks>=deadline:
            return finish("deadline")
        if rounds>=max_rounds:
            return finish("max_rounds")
        if idle>=no_progress:
            return finish("no_progress")
        if not queue:
            return finish("no_source")
        row = queue.pop(0)
        if (row["permit"]!="permit" or row["op"]!="discover" or binding.stage!="G1" or
            row["scope"]!=binding.scope or row["tenant"]!=binding.tenant or row["source"] not in {"catalog-A","rules-A"}
            or not set(row["fields"])<={"metadata","version"}):
            if not queue:
                return finish("denied")
            continue
        bounds = row["bounds"]
        if type(bounds.get("duration")) is not int or bounds["duration"]<0:
            return finish("bound_unavailable")
        if ticks+bounds["duration"]>deadline:
            if queue:
                continue
            return finish("deadline")
        key = (binding.tenant,binding.task,binding.subject,binding.purpose,binding.scope,binding.epoch,
               row["source"]," ".join(row["query"].casefold().split()),tuple(sorted(row["fields"])),binding.snapshot)
        reserved = wallet.reserve(key,bounds)
        if reserved!="reserved":
            if reserved in {"budget","bound_unavailable"} and queue:
                continue
            return finish(reserved)
        rounds += 1
        found = source.read(row,binding,current_epoch)
        if found is None:
            wallet.settle(key,None)
            return finish("denied")
        if row.get("unknown_cost"):
            wallet.settle(key,None)
            return finish("unobservable_cost")
        wallet.settle(key,bounds)
        ticks += bounds["duration"]
        gain = unresolved & found
        idle = 0 if gain else idle+1
        unresolved -= gain
