CREATE TABLE specification(
    tenant TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0),
    specification BLOB NOT NULL, gold BLOB NOT NULL, PRIMARY KEY(tenant,id,revision)
) STRICT;
