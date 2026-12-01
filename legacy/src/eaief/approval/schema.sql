CREATE TABLE IF NOT EXISTS approval_policy (
    tenant TEXT NOT NULL, target TEXT NOT NULL,
    epoch INTEGER NOT NULL CHECK (epoch > 0), revision INTEGER NOT NULL CHECK (revision > 0),
    enabled INTEGER NOT NULL CHECK (enabled IN (0,1)),
    requester BLOB NOT NULL, approver BLOB NOT NULL, executor BLOB NOT NULL,
    CHECK (requester != approver AND approver != executor AND requester != executor),
    PRIMARY KEY (tenant,target)
);
CREATE TABLE IF NOT EXISTS approval_effect (
    tenant TEXT NOT NULL, operation TEXT NOT NULL, target TEXT NOT NULL,
    request_sha256 TEXT NOT NULL, approval_sha256 TEXT NOT NULL, quantity INTEGER NOT NULL,
    PRIMARY KEY (tenant,operation)
);
CREATE TABLE IF NOT EXISTS approval_audit (
    seq INTEGER PRIMARY KEY, tenant TEXT, operation TEXT, request_sha256 TEXT,
    approval_sha256 TEXT, outcome TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approval_withdrawal (
    tenant TEXT NOT NULL, target TEXT NOT NULL, approval_sha256 TEXT NOT NULL,
    PRIMARY KEY (tenant,target,approval_sha256)
);
