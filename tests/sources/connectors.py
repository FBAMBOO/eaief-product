"""English synthetic connector fixtures; all databases, repositories and streams are local."""

import json
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

from pydantic import SecretStr

from eaief.kernel.errors import MissingRecord
from eaief.kernel.plugins import discover_plugins
from eaief.model import JsonObject
from eaief.ports.source_manifest import byte_address
from eaief.ports.source_runtime import SourceBinding

FIRST = {"one.txt": "First text", "gone-a.txt": "Old A", "gone-b.txt": "Old B"}
SECOND = {"one.txt": "Revised text", "two.txt": "Another text"}


class Archive:
    def __init__(self):
        self.values = {}
        self.entries = {}
        self.pages = {}
        self.content = {}
        self.blobs = self

    async def load(self, context, source, key):
        return self.values.get((context.tenant, source.id, key))

    async def publish(self, context, source, snapshot, document):
        self.values[context.tenant, source.id, snapshot.id] = document
        self.values[context.tenant, source.id, "latest"] = document

    async def put(self, context, content):
        address = byte_address(content)
        self.content[context.tenant, address] = content
        return address

    async def get(self, context, address):
        return self.content[context.tenant, address]

    async def publish_manifest(self, context, source, snapshot, header, capture):
        owner = context.tenant, source.id, snapshot.id
        for content in capture.blobs.values():
            await self.put(context, content)
        self.entries[owner] = capture.items
        self.pages[owner] = capture.pages
        await self.publish(context, source, snapshot, header)

    async def entry(self, context, source, snapshot, locator):
        try:
            return self.entries[context.tenant, source.id, snapshot.id][locator]
        except KeyError:
            raise MissingRecord("Snapshot entry unavailable.") from None

    async def page(self, context, source, snapshot, section, after, limit):
        owner = context.tenant, source.id, snapshot.id
        items = self.entries[owner] if section == "source_entries" else self.pages[owner]
        return {
            k: items[k].document() if section == "source_entries" else items[k]
            for k in sorted(k for k in items if k > after)[:limit]
        }


class Provider:
    def __init__(self, value):
        self.value = SecretStr(value)
        self.calls = []

    async def resolve(self, name):
        self.calls.append(name)
        return self.value


def binding(world, secret=None):
    archive = Archive()
    return SourceBinding(
        world.target("source", "src"),
        world.database.clock,
        archive,
        {"database": "secret://fixture/connection"} if secret else {},
        {"fixture": Provider(secret)} if secret else {},
        manifests=archive,
    )


def plugin(name, options, bound):
    return discover_plugins("eaief.sources")[name].factory(options)(bound)


def write_files(root, contents):
    root.mkdir(exist_ok=True)
    for path in root.glob("*.txt"):
        if path.name not in contents:
            path.unlink()
    for name, value in contents.items():
        (root / name).write_bytes(value.encode("utf-8"))


def git(root, *args, check=True):
    return (
        subprocess.run(
            [
                shutil.which("git") or "git",
                "-C",
                str(root),
                "-c",
                "user.name=Fixture curator",
                "-c",
                "user.email=curator@example.invalid",
                *args,
            ],
            capture_output=True,
            check=check,
        )
        .stdout.decode("utf-8")
        .strip()
    )


def commit(root, contents):
    write_files(root, contents)
    git(root, "add", "-A")
    git(root, "commit", "-m", "Synthetic observation")
    return git(root, "rev-parse", "HEAD")


SQL_OPTIONS = {
    "relation": "notices",
    "columns": ["key", "seq", "removed", "body"],
    "key": "key",
    "watermark": "seq",
    "deleted": "removed",
}
FIRST_ROWS = [("one", 1, 0, "First text"), ("gone-a", 2, 0, "Old A"), ("gone-b", 3, 0, "Old B")]
SECOND_ROWS = [
    ("one", 4, 0, "Revised text"),
    ("gone-a", 5, 1, "Old A"),
    ("gone-b", 6, 1, "Old B"),
    ("two", 7, 0, "Another text"),
]


def sql_oracle(rows):
    return {
        "notices/" + k: json.dumps(
            {"body": v, "key": k, "removed": d, "seq": s}, sort_keys=True, separators=(",", ":")
        ).encode()
        for k, s, d, v in rows
        if not d
    }


def sqlite_rows(path: Path, rows):
    with closing(sqlite3.connect(path)) as con, con:
        con.execute(
            "CREATE TABLE IF NOT EXISTS notices (key TEXT PRIMARY KEY, seq INTEGER, removed INTEGER, body TEXT)"
        )
        con.executemany("INSERT OR REPLACE INTO notices VALUES(?,?,?,?)", rows)


def wire_page(records, next_page=None):
    return json.dumps(
        {
            "records": [
                {"locator": k, "media_type": "text/plain", "content": v} for k, v in records.items()
            ],
            "next": next_page,
        }
    ).encode()


def authority():
    from eaief.model import AuthorityScope

    return AuthorityScope(domain="Fixture workshop", subjects=("notices",), predicates=("records",))


async def registered(world, svc, name="memory", options=None, refs=None):
    return await svc.register(
        world.request(),
        world.target("source", "src"),
        name,
        JsonObject(options if options is not None else {"records": FIRST}),
        refs or {},
        authority(),
        "internal",
    )
