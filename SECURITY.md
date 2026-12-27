# Security

## Reporting a security problem

Please report security problems privately, not as a public issue:
**[Report a vulnerability](https://github.com/c8501024/Hertzon/security/advisories/new)** (needs a GitHub account).
Only the maintainer sees the report until a fix is released.

Helpful in a report:

- the Hertzon version (**Help > About**) and the operating system,
- what an attacker could do, and what they need for it (for example a prepared project file or access to the network),
- the steps or a file that show the problem.

Of particular interest are the installers and the update from within Hertzon, opening or importing files from others,
the remote solving service ([docs/REMOTE.md](docs/REMOTE.md)), the MCP server ([docs/MCP.md](docs/MCP.md)) and the
handling of stored API keys.

A virus scanner that warns about a Hertzon download is usually a false alarm. Check the file as described below and
open a normal [issue](https://github.com/c8501024/Hertzon/issues) with the name of the scanner and of the detection.

## Supported versions

Fixes go into the next release. Only the [latest release](https://github.com/c8501024/Hertzon/releases/latest) is
supported.

## Checking a download

From the first release after 0.4.28 on, GitHub attests every installer and package of a release: the attestation states that this
exact file was built by the release workflow of this repository, and from which commit. To check a file, install the
[GitHub CLI](https://cli.github.com), sign in once with `gh auth login` and run

```bash
gh attestation verify <file> -R c8501024/Hertzon
```

Check an offline package before unpacking it: the attestation belongs to the whole `.zip` or `.tar.gz`. It proves where
a file comes from, not that it is free of errors. All attestations are listed
[on GitHub](https://github.com/c8501024/Hertzon/attestations).
