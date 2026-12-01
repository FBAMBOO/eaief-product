CREATE TABLE IF NOT EXISTS authority(token_hash TEXT,tenant TEXT,profile TEXT,role TEXT,actor TEXT,expires INTEGER,enabled INTEGER,
                                    PRIMARY KEY(token_hash,tenant,profile,role));
CREATE TABLE IF NOT EXISTS live(tenant TEXT,profile TEXT,revision INTEGER NOT NULL DEFAULT 0,sha TEXT,body BLOB,epoch INTEGER NOT NULL DEFAULT 0,serving_ref TEXT,
                               PRIMARY KEY(tenant,profile));
CREATE TABLE IF NOT EXISTS history(tenant TEXT,profile TEXT,revision INTEGER,pin TEXT,body BLOB,PRIMARY KEY(tenant,profile,revision));
CREATE TABLE IF NOT EXISTS stages(tenant TEXT,profile TEXT,rev INTEGER,pin TEXT,verb TEXT,auth TEXT,PRIMARY KEY(tenant,profile,rev,pin,verb));
CREATE TABLE IF NOT EXISTS requests(tenant TEXT,profile TEXT,actor TEXT,request_key TEXT,signature TEXT,result BLOB,PRIMARY KEY(tenant,profile,actor,request_key));
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,tenant TEXT,profile TEXT,actor TEXT,verb TEXT,revision INTEGER,request_key TEXT,signature TEXT,outcome TEXT);
CREATE TABLE IF NOT EXISTS backups(tenant TEXT,profile TEXT,pin TEXT,blob BLOB,PRIMARY KEY(tenant,profile,pin));
CREATE TABLE IF NOT EXISTS recovery(tenant TEXT,profile TEXT,ref TEXT,revision INTEGER,pin TEXT,body BLOB,restorer TEXT,state TEXT,validator TEXT,PRIMARY KEY(tenant,profile,ref));
CREATE TABLE IF NOT EXISTS replay_anchor(tenant TEXT,profile TEXT,ref TEXT,revision INTEGER,pin TEXT,PRIMARY KEY(tenant,profile,ref));
