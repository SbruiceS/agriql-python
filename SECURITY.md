# Security

## Reporting a problem

Please report security problems privately through GitHub: open the repository's **Security** tab
and choose **Report a vulnerability**. Do not open a public issue for them. You will get an answer
within a week, and a fix or a plan within 30 days.

Only the latest release gets security fixes.

## What the client does

- **Library loading.** `libagriql_ffi` is looked for inside the installed package, then in an AgriQL
  source checkout next to it, then on the system library path. The current directory is never
  searched. `AGRIQL_FFI` must be an absolute path and is then the only file tried. On Linux and
  macOS a library, or its directory, that another user can write is refused.
- **Credentials.** Passwords and tokens are handed to the library in a buffer that is wiped
  after the call. They are never logged or put in exception messages.
- **Transport.** `agriql/2` runs over TLS 1.3 with channel-bound authentication in the `token`,
  `password` and `mtls` modes. The client adds no cryptography of its own. The plaintext legacy
  protocol (`protocol=1`) connects to loopback addresses only.
- **Input.** Strings containing NUL, invalid ports, database names that are not plain
  identifiers, and SQL lines that would be read as protocol commands are rejected before
  anything is sent. A legacy-protocol reply is capped at 64 MiB.
