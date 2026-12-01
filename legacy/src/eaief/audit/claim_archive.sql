CREATE TABLE claim (
    tenant TEXT NOT NULL, task TEXT NOT NULL, id TEXT NOT NULL, body BLOB NOT NULL,
    PRIMARY KEY (tenant,task,id)
);
CREATE TABLE origin (
    tenant TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
    producer TEXT NOT NULL, body BLOB NOT NULL, PRIMARY KEY (tenant,kind,id,revision)
);
CREATE TABLE claim_grant (
    tenant TEXT NOT NULL, task TEXT NOT NULL, id TEXT NOT NULL,
    token_sha256 TEXT NOT NULL, expires INTEGER NOT NULL,
    PRIMARY KEY (tenant,task,id,token_sha256)
);
CREATE TABLE origin_grant (
    tenant TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
    token_sha256 TEXT NOT NULL, expires INTEGER NOT NULL,
    PRIMARY KEY (tenant,kind,id,revision,token_sha256)
);
