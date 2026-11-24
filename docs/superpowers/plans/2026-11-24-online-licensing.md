# Online Licensing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver a tested independent Windows grading client, seller management UI and machine-bound online licensing service for the approved three tiers.

**Architecture:** Keep original payloads untouched. A Python service owns prices, grants, device sessions and administration; independent client verifies signed online responses before model calls and platform writes. Separate client/server signing protocol from domain storage and UI.

**Tech Stack:** Existing Python/Tk client; FastAPI, SQLAlchemy, cryptography Ed25519, uvicorn; SQLite locally, PostgreSQL deployment support. Pin installed versions in lock files.

**Spec:** ../specs/2026-11-24-online-licensing-design.md (approved by user 2026-11-24).

## Global Constraints

- Monthly CNY15/1 calendar month; half-year CNY70/6 calendar months; permanent CNY120/no expiry. First activation starts term, month end clamps.
- Manual issuing bound to one machine; online check before model and platform writes; no offline grace. Buyer supplies model Key.
- Independent source only; no original activation patch, proprietary bytecode or resources in commercial package.
- HTTPS in production; secrets server-side; DPAPI local credentials; no answer, grade or model Key transmitted to licensing service.
- Do not purchase/deploy paid resources or submit real grades. Production entry and platform tests await provided targets.

## Review Focus

- Concurrent replay of activation/renewal must not extend twice (server transaction test).
- A stale device/session after rebind must fail immediately; no unredeemed code can restore old device (rebind test).
- Network/tampered/replayed signature cannot permit model or platform side effects (client and workflow tests).
- Administrative CSRF, brute force, HTML injection and accidental secret logging (HTTP/admin tests).
- Month-end/leap-year boundaries, price snapshots and permanent/blocked renewals (domain tests).

## Shared interfaces

Protocol `license_shared/protocol.py`: PRODUCT_ID='ai-grading-workstation', VERSION=1, `sign_payload(private_key_b64: str,payload: dict)->dict` returns `{payload,signature}`, `verify_payload(public_key_b64,envelope,*,machine_code,nonce,now=None)->dict`. Payload binds product/version/machine_code/nonce, active boolean, session_token/session_id, server_time, valid_until (5 minute response validity), expires_at (nullable), plan_code, license_id. Session bearer is a random per-device secret, renewed only on activation; signed replies bind fresh request nonce. Public key is pinned in distributed client config, not fetched as trust root.

Service store `LicenseStore(database_url: str,pepper: str,clock=None)`: `plans()->list`, `issue(machine_code,plan_code,order_note='')->dict` (new plaintext code once), `activate(machine_code,code)->dict`, `verify(machine_code,session_token)->dict`, `licenses()->list`, `codes()->list` (never plaintext), `audit()->list`, `set_status(license_id,blocked,reason)`, `rebind(license_id,machine_code,reason)->dict` (new one-time transfer code, old sessions and unredeemed codes invalidated), `reissue(code_id,reason)->dict` (unused codes only; consumed requires support action), `revoke_code(code_id,reason)`, `update_plan(plan_code,price_cents,months)`. Business errors raise `LicenseError` with safe user-facing text; invalid requests reveal no code existence. Server owns private key and HMAC pepper. Admin passwords use scrypt; no default password.

### Task 1: Shared protocol and domain store

**Files:** create license_shared/{__init__,protocol}.py; license_server/{__init__,store,security,settings}.py; tests/test_license_protocol.py, tests/test_license_store.py.

- [ ] Write protocol tampering/nonce/device tests and calendar/idempotency/renewal/rebind/price/concurrency tests; run to observe missing implementation.
- [ ] Implement strict signed JSON, integer UTC seconds, base64url keys, machine validation, transactional version-1 schema, HMAC code digests and atomic grants.
- [ ] Run tests and verify every boundary above, including current machine blocked against new code.

### Task 2: Client credential and enforcement module (parallel after frozen interfaces)

**Files:** create licensing/{__init__,client}.py, tests/test_license_client.py.

**Interfaces:** `LicenseClient(base_url,public_key,store_dir,*,machine_code=None,session=None,allow_loopback=False)`; `machine_code` string; `activate(code)->dict`, `check()->dict`, `require_active()->dict`; `LicenseDenied` exception; `machine_code()` derives Windows installation hash; `from_config(path=None,store_dir=None)->LicenseClient`. HTTP POST /api/v1/activate `{product,version,machine_code,code,nonce}` and POST /api/v1/check `{product,version,machine_code,session_token,nonce}` return signed protocol envelope. Session stored encrypted only. Main implementation owns desktop Tk UI integration.

- [ ] Test failure before implementation: signed HTTP success, invalid signature/nonce/machine, offline, HTTP downgrade/redirect, persistent DPAPI and no plaintext credentials.
- [ ] Implement strict URL checks, finite timeout, no redirects/netrc, request nonces and request elapsed freshness validation; never trust a cached positive result for require_active.
- [ ] Run client tests using real local HTTP where practical, fake DPAPI only on non-Windows test paths.

### Task 3: Seller web UI and admin security (parallel)

**Files:** create license_server/admin.py and license_server/templates/*; tests/test_license_admin.py. Do not change store or shared protocol.

**Interfaces:** `install_admin(app,store,settings)` mounts /admin login/dashboard and POST admin actions. Settings attributes admin_username, admin_password_hash, admin_session_secret, production, admin_session_seconds=1800. Admin session random server-side token (not password), HttpOnly/SameSite=Strict/Secure in production, CSRF token, expiring server-side session; limit login attempts. Store APIs above are the only business write surface. UI Chinese, three prices, issue/query/rebind/block/restore/unused-code-reissue/revoke/plan-update/audit.

- [ ] Write HTTP tests unauthenticated denial, login throttling, CSRF, escaped note, all seller actions and no plaintext code history.
- [ ] Implement management UI with escaped HTML and safe one-time code display; don't expose admin JSON endpoints publicly.
- [ ] Run tests and manually exercise actual page later with main integrator.

### Task 4: HTTP service, setup, desktop integration and packaging

**Files:** create license_server/{app,__main__,cli}.py, tools/{setup_license_demo,build_commercial}.py; modify replica/{app,core,workflow,platform}.py; add tests/test_license_http.py and tests/test_license_enforcement.py; create delivery documentation/config templates.

- [ ] Write server HTTP and enforcement tests first: product/version/nonces, rate limiting, no privileged APIs, blocked callback before model and each platform write; verify expected failures.
- [ ] Implement HTTP signing adapter, bounded requests, configuration validation, one-time local setup and reset-free startup. Production requires HTTPS origin, durable secrets and PostgreSQL database URL; local server binds only loopback by default.
- [ ] Integrate activation window via worker queue, persistent credential status; add require_active callbacks at grading/network and platform boundaries. No blocking network on Tk thread; keep record/export available. Manual type startup blank with no list.
- [ ] Provide two desktop launchers: seller opens local admin URL, buyer starts standalone client. Package buyer executable without server private data; explicit public config points to development loopback until production supplied.
- [ ] Run full suite, independent source smoke, buyer executable smoke, real local service/admin/client/model fixture end-to-end. No external paid model request.

### Task 5: Review, evidence and deployment handoff

**Files:** docs/commercial/{使用说明,部署说明,验收报告,功能对照}.md, docs/superpowers/plans/2026-11-24-online-licensing-progress.md.

- [ ] Record UI/function parity matrix from existing audit with truthful statuses; do not mark old gaps resolved by licensing.
- [ ] Fresh independent security/code review; fix important findings with regression tests and rerun affected/full suites.
- [ ] CUA seller UI manual issue + independent buyer activation acceptance; final screenshots if available and no credentials printed. Observe outcome then browser-complete marker.
- [ ] Document backup/recovery, key retention, HTTPS deployment, operator password entry, production blockers and exact safe next action.

## Execution rulings

- User explicitly authorized development after reviewing design; continue implementation without another plan approval loop. Use current session plus bounded parallel modules and final fresh review.
- Repository has no commits and no configured author. Work on codex/commercial-online branch in place; additive independent directories and scoped edits preserve untracked prior work. Do not invent user's git identity or delete their files to force a worktree.
- This plan implements the local commercial authorization foundation; full original parity and production/platform acceptance are tracked explicitly, not mislabeled complete when unavailable.
