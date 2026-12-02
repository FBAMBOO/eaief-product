"""Load a single, bounded YAML document through PyYAML's safe scalar constructors."""

from importlib.resources import files

import yaml
from pydantic import JsonValue
from yaml.events import AliasEvent, CollectionEndEvent, CollectionStartEvent, ScalarEvent
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from eaief.kernel.errors import InvalidValue
from eaief.model import JsonObject
from eaief.model.policy import MAX_BUNDLE_BYTES, Bundle, Condition

MAX_BYTES = MAX_BUNDLE_BYTES
DEFAULT_ADMIN_ROLE = "administrator"
MAX_DEPTH = 24
MAX_NODES = 4096


def load_bundle(source: str) -> JsonObject:
    """Parse one safe document. Bound input and expanded trees and reject duplicate keys."""
    try:
        if len(source) > MAX_BYTES or len(source.encode("utf-8")) > MAX_BYTES:
            raise InvalidValue("Policy bundle exceeds the size limit.")
        depth = nodes = 0
        for event in yaml.parse(source, Loader=yaml.SafeLoader):
            if isinstance(event, (CollectionStartEvent, ScalarEvent, AliasEvent)):
                nodes += 1
            depth += isinstance(event, CollectionStartEvent) - isinstance(event, CollectionEndEvent)
            if nodes > MAX_NODES or depth > MAX_DEPTH:
                raise InvalidValue("Policy bundle exceeds the structural limits.")
        loader = yaml.SafeLoader(source)
        try:
            expanded_bytes = 0
            remaining = MAX_NODES

            def expand(node: Node, level: int) -> JsonValue:
                nonlocal remaining, expanded_bytes
                remaining -= 1
                if remaining < 0 or level > MAX_DEPTH:
                    raise InvalidValue("Expanded policy exceeds the structural limits.")
                if isinstance(node, MappingNode) and node.tag == "tag:yaml.org,2002:map":
                    values: dict[str, JsonValue] = {}
                    for key_node, value_node in node.value:
                        key = expand(key_node, level + 1)
                        if not isinstance(key, str) or key in values:
                            raise InvalidValue("Policy keys must be unique strings.")
                        values[key] = expand(value_node, level + 1)
                    return values
                if isinstance(node, SequenceNode) and node.tag == "tag:yaml.org,2002:seq":
                    return [expand(child, level + 1) for child in node.value]
                if isinstance(node, ScalarNode) and node.tag == "tag:yaml.org,2002:str":
                    # Bound expanded scalar bytes as well as node count (a large shared literal).
                    expanded_bytes += len(node.value.encode("utf-8"))
                    if expanded_bytes > MAX_BYTES:
                        raise InvalidValue("Expanded policy exceeds the size limit.")
                    return str(loader.construct_scalar(node))
                raise InvalidValue("Only string scalars, sequences and mappings are allowed.")

            root = loader.get_single_node()
            value = None if root is None else expand(root, 1)
        finally:
            loader.dispose()
    except (yaml.YAMLError, RecursionError, UnicodeError):
        raise InvalidValue("Invalid policy YAML.") from None
    if not isinstance(value, dict):
        raise InvalidValue("A policy bundle must be a mapping.")
    document = JsonObject(value)
    Bundle.read(document)
    return document


def default_bundle(role: str = DEFAULT_ADMIN_ROLE) -> JsonObject:
    """Bind the packaged administrative rules to the operator's chosen bootstrap role."""
    document = load_bundle(files(__package__).joinpath("default.yaml").read_text(encoding="utf-8"))
    if role == DEFAULT_ADMIN_ROLE:
        return document
    if not role.strip():
        raise InvalidValue("The bootstrap role needs a name.")
    data = Bundle.read(document)
    rules = []
    for rule in data.rules:
        terms = [
            term.model_copy(update={"value": role})
            if isinstance(term, Condition)
            and term.attribute == "principal.roles"
            and term.value == DEFAULT_ADMIN_ROLE
            else term
            for term in rule.when
        ]
        rules.append(rule.model_copy(update={"when": terms}))
    bound = JsonObject(data.model_copy(update={"rules": rules}).model_dump(mode="json"))
    Bundle.read(bound)
    return bound
