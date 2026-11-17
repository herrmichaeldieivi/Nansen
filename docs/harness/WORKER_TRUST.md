# Mock worker, approval and evidence trust

`WorkerAuthenticator`, `EvidenceVerifier` and `ApprovalValidator` are interfaces.
The concrete implementations are test fixtures: explicitly registered mock
worker IDs and HMAC keys; a fixture-only approval issuer and database-backed
validator; and a mock signal verifier. Unknown identities, tampered signatures,
wrong lease/action/fence/digest/sequence, duplicate claims, and non-MOCK evidence
are rejected. Sequence updates and acceptance are transactional. Test keys and
fixture approvals are not credentials, user authentication or production trust.
The only accepted provider is `MOCK_MY_ASSIST`; production mode always fails.

An approval row binds action, complete request digest, tenant/provider/account,
operation, resource, policy version, expiry and fixture approver. For mock
finalisation the digest includes the synthetic EUR 75.00 and a fixed fixture
document reference/hash; upload binds the same document. These are test data,
not a live checkout observation or a real student document. The validator
checks revocation and expiry at claim and again at the execution barrier. No
caller `approved=True` or arbitrary actor string is accepted. Future integration
must authenticate the real owner through the existing spine, and use its cover
and invalidation rules; this test fixture must be removed from any live path.

The bridge verifies the Build 2 browser's in-memory result HMAC before the mock
worker signs a coordinator envelope. The receiving side checks registered identity,
active database lease and fence, exact command digest, sequence and allowlisted
mock observations. An HMAC authenticates only the holder of its shared test key;
it does not independently establish that a portal event happened. Receipt
confirmation requires a *separate* read and matching course/semester/receipt,
but both mock worker identities in the demo run in one Python process; this is
not a production independent trust boundary. No screenshots or raw documents are
stored. The event ledger stores no portal passwords or card data.

Production needs independently provisioned workload identity, encrypted and
authenticated transport, trusted evidence storage, signed short-lived job grants,
a persistent anti-replay policy, scoped approvals, audit/retention controls, and
security/privacy review. Direct SQL access can modify tables, including events;
database privilege separation/immutable audit storage is not implemented.
