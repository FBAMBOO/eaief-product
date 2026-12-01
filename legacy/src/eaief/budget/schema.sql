CREATE TABLE origin (one INTEGER PRIMARY KEY CHECK (one=1), source_uri TEXT NOT NULL);
CREATE TABLE accounts (
    unit TEXT PRIMARY KEY, capacity INTEGER NOT NULL, held INTEGER NOT NULL DEFAULT 0, spent INTEGER NOT NULL DEFAULT 0,
    CHECK (capacity>0 AND held>=0 AND spent>=0 AND held+spent<=capacity)
);
CREATE TABLE steps (
    id TEXT PRIMARY KEY, prompt_ref TEXT NOT NULL, needs TEXT NOT NULL, dependencies TEXT NOT NULL, actor TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'planned', worker TEXT, fence INTEGER NOT NULL DEFAULT 0,
    lease_to INTEGER, question TEXT, question_until INTEGER, intent TEXT UNIQUE, cancel INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE reservations (
    step TEXT NOT NULL REFERENCES steps(id), unit TEXT NOT NULL REFERENCES accounts(unit), amount INTEGER NOT NULL CHECK(amount>0),
    PRIMARY KEY(step,unit)
);
CREATE TABLE events (
    seq INTEGER PRIMARY KEY, step TEXT NOT NULL REFERENCES steps(id),revision INTEGER NOT NULL,
    state TEXT NOT NULL, detail TEXT NOT NULL, at INTEGER NOT NULL, UNIQUE(step,revision)
);
CREATE TABLE cancel_requests (
    step TEXT NOT NULL REFERENCES steps(id),revision INTEGER NOT NULL,phase TEXT NOT NULL,at INTEGER NOT NULL,PRIMARY KEY(step,revision)
);
