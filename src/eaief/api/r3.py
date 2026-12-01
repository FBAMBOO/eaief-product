"""Bounded local SDK for the R3 create_task and get_operations operations."""
from contextlib import closing
from hashlib import sha256
import http.client
import json
from pathlib import Path
import ssl
from urllib.parse import quote

from jsonschema import Draft202012Validator, FormatChecker
import rfc8785


def _contract(directory, name, digest):
    raw = (directory / name).read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"Contract digest mismatch for {name}")
    return json.loads(raw)


def _unique_members(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate JSON member")
    return value


class LocalOperations:
    """Talk only to the designated loopback SIM. Each read goes back to the service."""

    def __init__(self, contracts, port, *, tenant, token, tls_context=None):
        directory = Path(contracts)
        schema = _contract(directory, "eaief.v2.schema.json", "7bbe5871d58556bbe292e715f7d66e6af60a1fab39b60f666261ea40bd38d6b7")
        api = _contract(directory, "openapi.v2.json", "77c995f88b4df5dea074d3da4565bbfea51cac74536849e1a0d5b2c457f6e1e2")
        producers = _contract(directory, "trusted_producers.json", "91329a1832c4784b2763c2741a76971f2da1aa37954c239fa8aa2e827f89fbbd")
        self.port = port
        if tls_context is not None and (not tls_context.check_hostname or tls_context.verify_mode != ssl.CERT_REQUIRED):
            raise ValueError("Local TLS must verify the service certificate and endpoint")
        self.tls_context = tls_context
        self.tenant = tenant
        self.token = token
        self.wire = api["info"]["version"]
        self.producer = producers["Operation"]
        self.routes = {op["operationId"]: (method.upper(), api["servers"][0]["url"] + path, op["responses"])
                       for path, methods in api["paths"].items() for method, op in methods.items()
                       if op["operationId"] in {"create_task", "get_operations"}}
        self.schemas = {
            name: Draft202012Validator({"$defs": schema["$defs"], "$ref": "#/$defs/" + name},
                                       format_checker=FormatChecker())
            for name in ("Operation", "Problem")
        }

    def _read_path(self, operation_id):
        if not isinstance(operation_id, str) or not operation_id or operation_id in {".", ".."} or "/" in operation_id:
            raise ValueError("Expected one operation ID")
        return self.routes["get_operations"][1].replace("{id}", quote(operation_id, safe=""))

    def create_task(self, command, idempotency_key):
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 256:
            raise ValueError("Expected a nonempty idempotency key of at most 256 characters")
        return self._request("create_task", self.routes["create_task"][1],
                             body=rfc8785.dumps(command), headers={"Idempotency-Key": idempotency_key})

    def get_operation(self, operation_id):
        return self._request("get_operations", self._read_path(operation_id), operation_id=operation_id)

    def _request(self, op, path, *, body=None, headers=None, operation_id=None):
        verb, _, responses = self.routes[op]
        request_headers = {"Authorization": "Bearer " + self.token, "EAIEF-Contract": self.wire}
        if body is not None:
            request_headers.update({"Content-Type": "application/json", **headers})
        if self.tls_context is None:
            connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        else:
            connection = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=5, context=self.tls_context)
        with closing(connection) as client:
            client.request(verb, path, body, request_headers)
            with client.getresponse() as response:
                status = response.status
                media = response.headers.get_content_type()
                spec = responses.get(str(status), {}).get("content", {})
                # The pinned R3 REST producer emits its signed Problem body as application/json.
                if status >= 400 and media == "application/json" and "application/problem+json" in spec:
                    media = "application/problem+json"
                if media not in spec:
                    raise ValueError("Undeclared HTTP status or response media type")
                name = spec[media]["schema"]["$ref"].rsplit("/", 1)[1]
                value = json.loads(response.read().decode("utf-8"), object_pairs_hook=_unique_members)
                rfc8785.dumps(value)
                self.schemas[name].validate(value)
                if name == "Problem":
                    if value["status"] != status:
                        raise ValueError("Problem status disagrees with HTTP")
                else:
                    location = self._read_path(value["operation_id"])
                    if (value["tenant"] != self.tenant or value["producer_ref"] != self.tenant + ":" + self.producer or
                            value["status_url"] != location or (operation_id is not None and value["operation_id"] != operation_id) or
                            response.getheader("Location", location) != location):
                        raise ValueError("Operation binding disagrees with the request or signed producer")
                return status, value
