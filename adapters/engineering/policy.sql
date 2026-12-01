CREATE TABLE role_key(tenant TEXT NOT NULL, role TEXT NOT NULL, public_key BLOB NOT NULL, PRIMARY KEY(tenant,role), UNIQUE(tenant,public_key));
CREATE TABLE team_access(tenant TEXT NOT NULL, actor TEXT NOT NULL, team TEXT NOT NULL, method TEXT NOT NULL, PRIMARY KEY(tenant,actor,team,method));
CREATE TABLE report_subscription(
  tenant TEXT NOT NULL, actor TEXT NOT NULL, team TEXT NOT NULL, subscription TEXT NOT NULL,
  recipient TEXT NOT NULL, inbox TEXT NOT NULL, starts INTEGER NOT NULL, ends INTEGER NOT NULL,
  max_deliveries INTEGER NOT NULL CHECK(max_deliveries>0), CHECK(starts<ends),
  PRIMARY KEY(tenant,subscription)
);
