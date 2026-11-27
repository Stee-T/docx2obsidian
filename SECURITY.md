# Security Policy

## Supported versions

| Version | Supported |
|---|---|
| 1.x | ✅ |

## Reporting a vulnerability

This project processes local `.docx` files with standard-library Python and Pandoc. It performs **no network I/O at conversion time** (the optional `--install-pandoc` bootstrap downloads from the official pandoc GitHub release, SHA256-verified, and is an explicit user action).

If you believe you found a security issue (e.g. a path-traversal or archive extraction issue in the OOXML handling, a command-injection vector in the orchestrator, or a malicious-docx crash worth treating as memory-safety), please use **GitHub private vulnerability reporting** on this repository (Security tab → "Report a vulnerability") rather than a public issue.

We aim to acknowledge within 5 business days.

## Notes for reporters

- Malformed-docx stability bugs (crashes, hangs) are welcome as normal issues unless you believe they cross a trust boundary.
- The converter intentionally accepts untrusted `.docx` structure; findings should demonstrate impact beyond "it parsed weird XML".
