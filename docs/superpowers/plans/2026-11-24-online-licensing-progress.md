# Implementation ledger — plan: docs/superpowers/plans/2026-11-24-online-licensing.md

Design approved by user 2026-11-24. Core local implementation complete; packaging/UI acceptance in progress.

Ruling: execute after explicit design/development approval; no repeated plan permission gate.
Ruling: empty uncommitted repository and no author; use codex feature branch in existing workspace, preserve prior untracked files. No synthetic user identity/initial mass commit.
Ruling: local development uses loopback service; production activation requires real deployment and a buyer build pinned to its public key. No claim local build is a deployed product.
Pre-flight: server/store, admin and client share the frozen protocol and LicenseStore interface in the plan. Main owns protocol/server/store and desktop integration; agents have disjoint client/admin file scopes.

Task 1: complete — shared protocol5/domain13 tests pass; first red observed missing modules. SQLAlchemy SQLite transaction and PostgreSQL advisory-lock code paths implemented; actual PostgreSQL server untested.
Task 2: complete — client24 tests pass, including real loopback HTTP and Windows DPAPI, malicious replies and embedded frozen trust configuration. Corrupt cache fails closed but explicit activation can recover.
Task 3: complete — seller administration15 tests pass, including real SQLite/scrypt lifecycle. Single-use CSRF prevents replaying a write form.
Task 4: implementation complete; full local suite101 tests pass and source GUI smoke passes five tabs, manual type and activation window. Real HTTP end-to-end seller->buyer->model fixture->record/export->revoke passes. Three executables built and actual-executable acceptance passed; Python3.15 abi3t compatibility DLL explicitly bundled after reproduced missing-DLL failure. Embedded-browser login compatibility fix rebuilt into server; final verification refresh in progress.
Task 5: review complete with two important defects reproduced then fixed. Cross-store token replay now stable within a generation; revoked generations cannot revive. Fresh reviewer confirmed37 client/store tests and independent probes; no critical/important findings remain in reviewed scope. Minor stale credential_error also cleared with red/green regression. Documentation/parity matrix written. CUA seller login page opened; user login pending. Production/domain and actual platform target pending user information.

Ruling: do not convert original40-row static audit into a claim of commercial UI parity. Independent client remains functionally partial; docs/commercial/功能对照.md tracks actual gaps.
Ruling: no deployment purchase, real student submission or paid provider call. All graded integration samples used local test model. Original/restored/customized exe payloads untouched.
Ruling: local activation requests must target the original server's current key; preserve server-settings.json/database together. No automatic new-key regeneration on app startup.

2026-11-24 login bug: fresh IAB form still403, unlike initial stale-page hypothesis. Safe diagnostics proved cookie/state/tokenmatchtrue, originfalse, opaquemarker and same-origin fetchmetadata. Fixed only nonproduction direct-loopback HTTP with mandatory matchingcookieCSRF andsame-originmetadata; production/crosssite/nonloopback/missingmetadata/wrongtoken remain403. ActualIABbad-password test now401normalform; currentTXTcredential pair matchedhash and realHTTPlogin200 without printingsecrets. Fresh focused reviewer17admintests+10independentprobes foundno materialbypass. User declared existingserver/domain, stillneed platform and hostname. Do not restart after handing back fresh form; doing so invalidates in-memory preauth.
