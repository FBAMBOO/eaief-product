"""Local descriptive CAP-04 evidence and context adapter. No connector for resource allocation."""
from hashlib import sha256
import json


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def quantity(value):
    check(type(value) is int and 0 <= value < 2**53, "An operating quantity must be a bounded integer")
    return value


def shortage(values):
    return max(0, quantity(values["demand"]) - quantity(values["capacity"]))


def qualify(raw, subject, task, impact):
    """Cross-check authenticated U01/U05 readbacks against their exact read-only native resource record."""
    source = json.loads(raw)
    pin = sha256(raw).hexdigest()
    check(subject == {"tenant":"site_east","role":"requester","actor":"resource-requester"}, "Unqualified subject")
    check(source["tenant"] == subject["tenant"] and source["policy"]["role"] == "analyst" and
          source["policy"]["allowed"] == "read-only comparison" and source["policy"].get("execution_approval") is None,
          "Descriptive-source authority is missing or incompatible")
    check(task["id"] == impact["task"] and source["scenario"] == task["id"] and task["state"] == "ready" and
          type(task["revision"]) is int and type(impact["revision"]) is int and task["revision"] == impact["revision"],
          "A current task and revision are required")
    check(task["scope"] == "CAP-04/sha256:" + pin and impact["source_sha256"] == pin and
          sha256(task["prompt"].encode()).hexdigest() == impact["prompt_sha256"], "Crossed task, source or prompt")
    check(isinstance(source["unit"], str) and source["unit"].strip(), "Missing operating unit")
    budget = quantity(source["budget"])
    unmet = shortage(source["baseline"])
    options = {}
    for option in source["options"]:
        key = option["id"]
        check(isinstance(key, str) and key.strip() and key not in options, "Ambiguous alternative")
        count = quantity(option["units"])
        cost = quantity(count * quantity(option["unit_cost"]))
        extra = quantity(count * quantity(option["unit_capacity"]))
        options[key] = dict(cost=cost, extra_capacity=extra, remaining_unmet=max(0, unmet-extra), feasible=cost<=budget)
    check(len(options) >= 2, "Two identified alternatives are required")
    other = shortage(source["counterevidence"])
    expected = dict(initial_unmet=unmet, options=options, counterevidence_unmet=other, budget=budget,
                    causal_claim="unsupported", gaps=[], unit=source["unit"], state="pending_human_decision")
    check(canonical({key:impact[key] for key in expected}) == canonical(expected),
          "Comparison differs from independent source readback")
    return dict(task=task["id"], tenant=subject["tenant"], prompt=task["prompt"], revision=task["revision"],
                raw_sha256=pin, findings=expected, policy=source["policy"])


def documents(readback, source):
    """V1 has original evidence and scope. A separately published V2 records the bounded recommendation."""
    key = readback["task"]
    pin = readback["raw_sha256"]
    return {
        "source": dict(task=key,source_sha256=pin,unit=source["unit"],baseline=source["baseline"],budget=source["budget"],
                       options=source["options"],counterevidence=source["counterevidence"]),
        "limits": dict(task=key,source_sha256=pin,policy=source["policy"],unresolved=["causal interpretation","staffing fairness","human decision"]),
        "tool": dict(task=key,source_sha256=pin,view="U05",operation="impact",parameters={},mode="read_only",
                     effect="none",execution_authority=False),
    }


class ResourceContext:
    def __init__(self, contexts, current):
        self.contexts = contexts
        self.current = current

    def reopen(self, ref):
        state, raw = self.current()
        packet = self.contexts.reopen(ref)
        form = packet["context"]
        check(form["tenant"] == state["tenant"] and form["task_id"] == state["task"] and
              form["subject_ref"] == "analyst" and form["budget"]["tool_calls"] == 0 and form["tool_refs"] == [],
              "Context carries an unrelated subject or executable tool")
        required = documents(state, json.loads(raw))
        selected = {item["kind"]:json.loads(item["text"]) for item in packet["documents"]}
        check(len(selected)==len(packet["documents"]) and set(selected) in (set(required),set(required)|{"revision-note"}),
              "Unexpected source or tool in projection")
        check(all(canonical(selected[k]) == canonical(v) for k,v in required.items()), "Source projection no longer matches the current resource")
        if "revision-note" in selected:
            check(canonical(selected["revision-note"]) == canonical(state["findings"]), "Revised findings no longer match")
        return packet

    def prepare(self, task):
        state, _ = self.current()
        check(task == state["task"], "Task outside the active intake")
        ref = self.contexts.prepare(task, state["prompt"], "full")
        self.reopen(ref)
        return ref

    def deliver(self, ref):
        self.reopen(ref)
        return self.contexts.deliver(ref)
