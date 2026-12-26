# Security

## Report a vulnerability

Please report it privately: on GitHub open the **Security** tab of this repository and choose **Report a
vulnerability**. Do not open a public issue, and do not attach real customer data.

Helpful: the version, what an attacker can do, and a small generated file that shows the problem. Fixes are published in a new version and named in [docs/CHANGELOG.md](docs/CHANGELOG.md).

## Supported versions

Only the newest version receives fixes.

## What counts

RecoverX opens damaged and possibly hostile card images and files. In scope, for example: a crafted image that runs
code, writes outside the chosen export folder, changes the source, or makes memory use grow without limit; formula or
HTML injection through file names into manifests and reports; and access to customer data by other local users.

Not in scope: attacks that need administrator rights on the same computer, and requests to add lock or encryption
bypasses.

More: [docs/16-security-architecture.md](docs/16-security-architecture.md) and
[docs/27-privacy-and-data-handling.md](docs/27-privacy-and-data-handling.md).
