CREATE TABLE host_sessions(
 token_sha256 TEXT PRIMARY KEY, tenant TEXT NOT NULL, actor TEXT NOT NULL, role TEXT NOT NULL,
 generation INTEGER NOT NULL CHECK(generation>0), expires INTEGER NOT NULL, enabled INTEGER NOT NULL CHECK(enabled IN(0,1)),
 profile BLOB NOT NULL, UNIQUE(tenant,actor)
) STRICT;
CREATE TRIGGER host_epoch BEFORE UPDATE ON host_sessions
WHEN NEW.generation <= OLD.generation
BEGIN SELECT RAISE(ABORT,'A changed host session must advance its generation'); END;
CREATE TABLE host_probes(
 token_sha256 TEXT NOT NULL, generation INTEGER NOT NULL, operation TEXT NOT NULL, transport TEXT NOT NULL,
 PRIMARY KEY(token_sha256,generation,operation,transport)
) STRICT;
CREATE TABLE host_audit(
 sequence INTEGER PRIMARY KEY, token_sha256 TEXT NOT NULL, generation INTEGER NOT NULL,
 operation TEXT NOT NULL, transport TEXT NOT NULL, outcome TEXT NOT NULL, at INTEGER NOT NULL
) STRICT;
CREATE TRIGGER invalidate_receiver_probe AFTER UPDATE ON host_sessions
BEGIN
 DELETE FROM host_probes WHERE operation='handoff_task' AND token_sha256 IN (
   SELECT token_sha256 FROM host_sessions WHERE tenant=NEW.tenant AND json_extract(profile,'$.recipient')=NEW.actor
 );
END;
