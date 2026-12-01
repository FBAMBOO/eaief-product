CREATE TABLE role_key(tenant TEXT NOT NULL, role TEXT NOT NULL, public_key BLOB NOT NULL, PRIMARY KEY(tenant,role), UNIQUE(tenant,public_key));
CREATE TABLE team_access(tenant TEXT NOT NULL, actor TEXT NOT NULL, team TEXT NOT NULL, method TEXT NOT NULL, PRIMARY KEY(tenant,actor,team,method));
