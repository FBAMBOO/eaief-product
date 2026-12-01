"""Administer nominated source registrations and recheck native M03 authority before projecting status."""
from contextlib import closing
from eaief.ui import Stale
from adapters.source import NativeEvents

OPS=("register","probe","refresh","suspend","revoke")
class SourceRegistry:
    descriptor=dict(id="U02",title="Source registration",columns=dict(registration="Registration status",auth_ref="Credential index",cursor="Last synchronized watermark",
                    deleted="Known deletions",health="Source status",pending="Events pending synchronization"),actions=dict(zip(OPS,("Register source","Read-only probe","Refresh source","Pause source","Revoke source"))),
                    parameters={op:{} for op in OPS})
    def __init__(self,resolve):
        self.resolve=resolve

    def _open(self,p):
        if p["role"]!="source_admin":raise PermissionError("Source steward required")
        return self.resolve(p)

    @staticmethod
    def _row(row):
        source,rev,state,auth,cursor,deleted,enabled=row
        return dict(id=source,revision=rev,state="partial" if state=="active" and (not enabled or cursor is None) else state,
                    registration=state,auth_ref=auth,cursor=cursor,deleted=deleted,health="available" if enabled else "disabled")
    @staticmethod
    def _select(db,p,key=None):
        query="""SELECT b.source_key,b.revision,b.state,b.auth_ref,b.cursor_value,b.deleted,s.active
                FROM eaief_source_workspace.bindings b JOIN eaief_store.tenant_source s USING(tenant,source_key)
                WHERE b.login=session_user AND b.tenant=%s AND b.actor=%s"""
        params=(p["tenant"],p["actor"])
        if key is not None:return db.execute(query+" AND b.source_key=%s FOR UPDATE OF b",(*params,key)).fetchone()
        return db.execute(query+" ORDER BY b.source_key",params).fetchall()

    def list(self,p):
        connect,_=self._open(p)
        with connect() as db:return [self._row(r) for r in self._select(db,p)]

    def execute(self,p,op,key,revision,parameters):
        connect,sync=self._open(p)
        if parameters or op not in OPS or type(revision) is not int:raise ValueError("Invalid source command")
        with connect() as db:
            row=self._select(db,p,key)
            if not row:raise PermissionError("No current assignment")
            if row[1]!=revision:raise Stale()
            state=row[2];cursor,deleted=row[4:6]
            if op=="probe" or op=="refresh":
                if state!="active" or not row[6]:raise PermissionError("Source is not active")
                with closing(sync(key)) as port:
                    grant,binding,witness=port._grant()
                    if grant["descriptor"]["auth_ref"]!=row[3]:raise PermissionError("Registered credential reference changed")
                    if op=="probe":
                        pending=NativeEvents(port._feed(grant)).read(binding[1],cursor or 0)
                        port._check_again((binding,witness))
                        return dict(self._row(row),pending=len(pending),health="observed")
                    port.sync(full=True)
                    info=port.health()
                    cursor=info["cursor"]
                    deleted=port.projection.db.execute("SELECT count(*) FROM objects WHERE source=? AND tenant=? AND principal=? AND epoch=? AND state='deleted'",binding).fetchone()[0] if grant["deletions_observable"] else None
            else:
                next_state={"register":("candidate","active"),"suspend":("active","suspended"),"revoke":(("active","suspended"),"revoked")}[op]
                allowed=next_state[0] if isinstance(next_state[0],tuple) else (next_state[0],)
                if state not in allowed:raise Stale("Incompatible current source state")
                state=next_state[1]
                cur=db.execute("UPDATE eaief_store.tenant_source SET active=%s WHERE tenant=%s AND source_key=%s",(state=="active",p["tenant"],key))
                if cur.rowcount!=1:raise PermissionError("Source entitlement unavailable")
            db.execute("""UPDATE eaief_source_workspace.bindings SET revision=revision+1,state=%s,cursor_value=%s,deleted=%s
                    WHERE login=session_user AND tenant=%s AND actor=%s AND source_key=%s AND revision=%s""",
                    (state,cursor,deleted,p["tenant"],p["actor"],key,revision))
            return self._row(self._select(db,p,key))
