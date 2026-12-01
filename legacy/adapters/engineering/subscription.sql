CREATE TABLE inbox_identity(recipient TEXT PRIMARY KEY);
CREATE TABLE report_delivery(
  tenant TEXT NOT NULL, subscription TEXT NOT NULL, release_seq INTEGER NOT NULL,
  team TEXT NOT NULL, recipient TEXT NOT NULL, version TEXT NOT NULL, image TEXT NOT NULL,
  content_sha256 TEXT NOT NULL, delivered_at REAL NOT NULL, workbook BLOB NOT NULL,
  PRIMARY KEY(tenant,subscription,release_seq)
);
