# Security Policy

## Reporting a Vulnerability

Email **priyank.salot@dbcorp.in**. Do not open a public issue.

Include:
- Description + impact
- Steps to reproduce (PoC if possible)
- Affected version(s)
- Suggested fix (optional)

You will get an acknowledgement within 72 hours and a status update within 7 days.

## Supported Versions

Latest minor on the current `0.x` line. Older versions are not patched.

## Scope

In scope:
- Path traversal bypassing `CSV_MCP_ALLOWED_DIRS`
- SQL injection via tool inputs
- Arbitrary code execution via crafted file
- Auth/authz issues in remote-MCP deployments
- Credential disclosure in logs or tool responses

Out of scope:
- Misconfiguration by operator (over-privileged DB user, broken allowlist)
- DoS via legitimate large-file ingestion (use `CSV_MCP_MAX_ROWS`)
- Issues in upstream dependencies (report to that project)
