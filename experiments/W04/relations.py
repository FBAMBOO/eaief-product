"""Build scoped relation candidates, index independent evidence roots, and invalidate consumers."""
from collections import defaultdict


class RelationIndex:
    def __init__(self, tenant, profile, ontology):
        if profile not in ("none", "partial", "mature"):
            raise ValueError("unknown ontology profile")
        self.tenant = tenant
        self.profile = profile
        self.ontology = ontology
        self.facts = {}
        self.projections = {}
        self.reverse = defaultdict(set)
        self.history = []
        self.probes = []

    def accept(self, row):
        if row["tenant"] != self.tenant:
            return "denied"
        key = row["source_id"]
        previous = self.facts.get(key)
        version=row.get("revision")
        highwater=previous["revision"] if previous else 0
        if row.get("allowed") is not True and not previous:
            return "denied"
        if type(version) is not int or version<1:
            row=dict(previous or row,revision=highwater,uncertain=True,withdrawn=True)
        elif previous and previous.get("uncertain") and (
                row.get("reconciled") is not True or row.get("allowed") is not True
                or row.get("verified") is not True or row.get("root") != previous.get("root")
                or version<=highwater):
            row=dict(previous,revision=max(highwater,version))
        elif previous and version<highwater:
            return "late_or_duplicate"
        elif previous and version==highwater:
            if row==previous:
                return "late_or_duplicate"
            row=dict(previous,withdrawn=True)
        if row.get("allowed") is not True:
            row=dict(row,withdrawn=True)
        self.facts[key] = dict(row)
        affected = set(self.reverse.pop(key, ()))
        terms = (row["name"], row["unit"], row["grain"])
        affected.update(use for use, saved in self.projections.items() if saved["terms"] == terms)
        for use in sorted(affected):
            old = self.projections.pop(use, None)
            if old:
                self.history.append({"use":use, "cause":key, "old":old["status"]})
                for dependency in old["sources"]:
                    self.reverse[dependency].discard(use)
        return "withdrawn" if row.get("withdrawn") else "recorded"

    def resolve(self, use, name, unit, grain):
        if use in self.projections:
            raise ValueError("use id is already active")
        candidates = [row for row in self.facts.values()
                      if row["name"] == name and row["unit"] == unit and row["grain"] == grain]
        permitted = [r for r in candidates if not r.get("withdrawn") and r.get("verified") is True]
        mapped = []
        for row in permitted:
            if self.profile == "none":
                mapped.append(row["entity"])
            else:
                # Consult a tenant-authorized mapping when available. Mapping cannot alter source access.
                mapped_id = self.ontology(self.tenant, row["source_id"])
                self.probes.append({"tenant":self.tenant, "source":row["source_id"], "mapped":mapped_id})
                mapped.append(mapped_id if mapped_id is not None else row["entity"])
        roots = sorted({row["root"] for row in permitted})
        identity = set(mapped)
        values = {row["value"] for row in permitted}
        status = "no_evidence" if not roots else "candidate" if len(identity)==len(values)==1 and None not in identity else "conflict"
        result = {"status":status,"roots":roots,"terms":(name,unit,grain),"sources":sorted(row["source_id"] for row in candidates),
                  "value":next(iter(values)) if status=="candidate" else None, "published":False}
        self.projections[use] = result
        for key in result["sources"]:
            self.reverse[key].add(use)
        return result
