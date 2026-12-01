"""Read verified task-scoped episodes from one delegated local memory source."""
from contextlib import closing
import sqlite3
from time import time

from ..scoped import ScopedSource, Unavailable, resource


def episode(root,event):
    policy=event["source_policy"]
    task=policy.get("task")
    if not isinstance(task,str) or not task or event.get("task")!=task:
        raise Unavailable("Memory task outside the delegated scope")
    try:
        dbpath=resource(root,policy.get("database"))
        with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True)) as db,db:
            db.execute("BEGIN")
            row=db.execute("SELECT revision,claim,confirmed,evidence,expires,revoked FROM episodes "
                           "WHERE tenant=? AND principal=? AND task=? AND episode=?",
                           (event["delegated_tenant"],event["delegated_principal"],task,event["source_key"])).fetchone()
            if (not row or type(row[0]) is not int or row[0]!=event["source_revision"] or row[2]!=1 or row[5]!=0
                    or not isinstance(row[1],str) or not row[1].strip() or not isinstance(row[3],str) or not row[3].strip()
                    or type(row[4]) is not int or row[4]<=time()):
                raise Unavailable("Memory entry is unconfirmed, expired, revoked or at a different version")
            verified=db.execute("SELECT 1 FROM confirmations WHERE tenant=? AND task=? AND episode=? AND revision=? AND "
                                "evidence=? AND claim=? AND confirmed=1",
                                (event["delegated_tenant"],task,event["source_key"],row[0],row[3],row[1])).fetchone()
            if not verified:
                raise Unavailable("Memory claim lacks an independent matching confirmation")
            return dict(episode=event["source_key"],task=task,revision=row[0],claim=row[1],evidence=row[3],expires=row[4])
    except (OSError,sqlite3.Error) as exc:
        raise Unavailable("Memory source unavailable") from exc


def open_source(catalog,native_root):
    return ScopedSource(catalog,native_root,"S07",episode)
