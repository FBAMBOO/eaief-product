CREATE TABLE observation(
    tenant TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0),
    observation BLOB NOT NULL, signature BLOB NOT NULL, PRIMARY KEY(tenant,id,revision)
) STRICT;
