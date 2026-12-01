CREATE TABLE retention_order(
 tenant TEXT NOT NULL,knowledge_id TEXT NOT NULL,revision INTEGER NOT NULL,scope BLOB NOT NULL,
 principal TEXT NOT NULL,operation TEXT NOT NULL CHECK(operation IN ('hold','inspect','release')),order_ref TEXT NOT NULL,
 valid_from INTEGER NOT NULL,valid_until INTEGER NOT NULL,enabled INTEGER NOT NULL,
 PRIMARY KEY(tenant,knowledge_id,revision,principal,operation,order_ref)
);
