CREATE TABLE principals(
 token_hash TEXT PRIMARY KEY, tenant TEXT NOT NULL, principal TEXT NOT NULL, role TEXT NOT NULL,
 expires INTEGER NOT NULL, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), public_key BLOB NOT NULL
);
CREATE TABLE native_scope(
 tenant TEXT NOT NULL, principal TEXT NOT NULL, role TEXT NOT NULL, scope BLOB NOT NULL, enabled INTEGER NOT NULL,
 PRIMARY KEY(tenant,principal,role,scope)
);
CREATE TABLE source_objects(
 tenant TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL, scope BLOB NOT NULL,
 sha256 TEXT NOT NULL, original BLOB NOT NULL, live INTEGER NOT NULL,
 PRIMARY KEY(tenant,kind,id,revision)
);
CREATE TABLE attestations(
 tenant TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
 statement BLOB NOT NULL, signature BLOB NOT NULL, live INTEGER NOT NULL,
 PRIMARY KEY(tenant,kind,id,revision)
);
