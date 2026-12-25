# Security Policy

## Supported Versions

We provide security updates for `develop` and for the last two stable (`X.Y`) release series of Spack. Security updates will be made available as patch (`X.Y.1`, `X.Y.2`, etc.) releases. For more on Spack's release structure, see [`README.md`](https://github.com/spack/spack#releases).

## Issues That Are Not Security Vulnerabilities

The following examples _do not_ constitute security vulnerabilities:

* **Vulnerabilities in Spack packages.** See https://github.com/spack/spack-packages/security instead.
* **Vulnerabilities in the underlying operating system.** Spack relies on a number of [system dependencies](https://spack.readthedocs.io/en/latest/installing_prerequisites.html) such as Python, git, and tar. Older versions of these dependencies may contain vulnerabilities, and users should not use Spack if they do not trust the operating system it is running on.
* **Intentionally disabling or bypassing security features.** For example, the use of `spack install --no-checksum` or manually tampering with the download URL or checksum is not considered secure and is a user-mistake instead of a security vulnerability.
* **Bugs that require running Spack with elevated privileges.** Spack should generally work without root/admin permissions. A package bug that requires running Spack with root access should be reported as a normal bug, not a security vulnerability.

When in doubt, open a vulnerability report and check with us.

## Issues That Are Security Vulnerabilities

The following examples _do_ constitute security vulnerabilities:

* **Insecure usage of our dependencies.** For example, the use of `eval`, `exec`, `pickle.loads`, or `subprocess.run(shell=True)` are standard features of Python. But without proper input validation, they can result in arbitrary code execution.
* **Vulnerabilities in CI.** For example, a vulnerability that allows exfiltration of private API keys would constitute a security vulnerability, not in Spack, but in our release pipeline.
* **Security features that do not work as expected.** For example, GPG signing keys, checksum validation, or other security features should work as expected.

This list is not exhaustive, and we encourage you to report when in doubt.

## Known Security Considerations

Spack installs software from source by executing the build system of a package. This build system can execute arbitrary code that may write to locations outside of the expected build stage or installation prefix. To limit the risk of this there are experimental build isolation and sandboxing features [in Spack](https://spack.readthedocs.io/en/latest/installing.html#build-isolation-and-sandboxing-linux) or sandboxing tools by third parties[^1][^2][^3].

[^1]: [spack-nono](https://github.com/kwryankrattiger/spack-nono)
[^2]: [bubblewrap](https://github.com/containers/bubblewrap)
[^3]: Container runtimes like [Apptainer](https://apptainer.org/), [Charliecloud](https://charliecloud.io/)

Spack reviews the security of our `builtin` package repository. However, third-party package repositories are not maintained by Spack maintainers. In particular, Spack executes all package files in order to generate dependency metadata, not just the packages you request. We are working on metadata caching and native sandboxing to limit the potential impacts of this. You should only use third-party package repositories from organizations you trust.

Some commands like `spack python` expose a full Python interpreter. These commands are designed to execute arbitrary code, this is not a mistake. Do not expose this part of the API to remote users you do not trust, e.g., via a web server.

An installation prefix with loose permissions could allow attackers to plant symlinks, thus causing Spack to write to arbitrary locations on disk. Always minimize the number of users trusted with write/execute permissions on the installation prefix.

## Reporting a Vulnerability

You can report a vulnerability using GitHub's private reporting feature:

1. Go to [github.com/spack/spack/security](https://github.com/spack/spack/security).
2. Click "Report a vulnerability" in the upper right corner of that page.
3. Fill out the form and submit your draft security advisory.

More details are available in [GitHub's docs](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing/privately-reporting-a-security-vulnerability).

## Timeline

We typically strive for the following timeline:

1. Reported vulnerabilities will be investigated and you can expect feedback within two days.
2. Accepted vulnerabilities will be fixed and a new release will be made within one week.
3. Vulnerabilities will be disclosed after a standard 90-day wait period to allow users time to upgrade.

If fixing the issue will take longer than this, we will discuss timeline options with you.
