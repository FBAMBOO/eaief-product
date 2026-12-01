"""Resolve a read-only tool descriptor and independently observed receipt in its approved audience."""
from contextlib import closing
import sqlite3

from ..scoped import ScopedSource, Unavailable, resource


def project(root,row):
    try:
        rule=row["source_policy"]["tools"][row["source_key"]]
        transport,tool,receipt=row["transport"],row["tool"],row["receipt"]
        fields=("protocol","schema","audience","credential_mode")
        contract=("fixture-tool/v1","read-only/v1","fixture-port","delegated_reference")
        if (tuple(row[k] for k in fields)!=contract or tuple(rule[k] for k in fields)!=contract
                or rule["tool"]!=tool or tool!="read" or rule["transport"]!=transport
                or transport not in ("API","MCP","CLI") or rule["receipt"]!=receipt
                or type(rule["revision"]) is not int or rule["revision"]!=row["source_revision"]
                or set(row)-set(fields)-{"transport","tool","receipt","independent_effect","source_policy","source_key",
                    "source_revision","delegated_tenant","delegated_principal"}):
            raise Unavailable("Tool descriptor outside delegated contract")
        dbpath=resource(root,rule["receiver"])
        with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True)) as receiver:
            observations=receiver.execute("SELECT outcome FROM observations WHERE tenant=? AND principal=? AND object_key=? "
                "AND revision=? AND transport=? AND tool=? AND receipt=? AND protocol=? AND audience=?",
                (row["delegated_tenant"],row["delegated_principal"],row["source_key"],row["source_revision"],transport,
                 tool,receipt,row["protocol"],row["audience"])).fetchall()
        return dict(tool=tool,receipt=receipt,effect="verified" if observations==[("observed",)] else "unknown")
    except (OSError,KeyError,ValueError,TypeError,sqlite3.Error) as exc:
        raise Unavailable("Unavailable tool source") from exc


def open_source(catalog,native_root):
    return ScopedSource(catalog,native_root,"S10",project)
