-- Provision in the upstream TaskSpec/evidence service. ProfileGate opens this database read-only.
CREATE TABLE task_specs(
    tenant TEXT NOT NULL, subject TEXT NOT NULL, task TEXT NOT NULL, stage TEXT NOT NULL,
    serial INTEGER NOT NULL CHECK(serial>0), document TEXT NOT NULL,
    PRIMARY KEY(tenant,subject,task,stage)
) STRICT;
CREATE TABLE grants(
    token_hash TEXT NOT NULL, tenant TEXT NOT NULL, subject TEXT NOT NULL,
    task TEXT NOT NULL, stage TEXT NOT NULL, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
    expires INTEGER NOT NULL, PRIMARY KEY(token_hash,task,stage)
) STRICT;
CREATE TABLE probe_observations(
    tenant TEXT NOT NULL, subject TEXT NOT NULL, task TEXT NOT NULL, scope TEXT NOT NULL,
    epoch TEXT NOT NULL, snapshot TEXT NOT NULL, source TEXT NOT NULL, query TEXT NOT NULL,
    requirement TEXT NOT NULL, PRIMARY KEY(tenant,subject,task,scope,epoch,snapshot,source,query,requirement)
) STRICT;
