CREATE TABLE proposals(
 tenant TEXT NOT NULL,knowledge_id TEXT NOT NULL,revision INTEGER NOT NULL,
 author TEXT NOT NULL,metadata BLOB NOT NULL,digest TEXT NOT NULL,enabled INTEGER NOT NULL,
 PRIMARY KEY(tenant,knowledge_id,revision)
);
