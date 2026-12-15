# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import pytest

import spack.audit
import spack.paths
from spack.main import SpackCommand
from spack.test.conftest import MockHTTPResponse

audit = SpackCommand("audit")


@pytest.mark.parametrize(
    "pkgs,expected_returncode",
    [
        # A single package with issues, should exit 1
        (["wrong-variant-in-conflicts"], 1),
        # A "sane" package should exit 0
        (["mpileaks"], 0),
        # A package with issues and a package without should exit 1
        (["wrong-variant-in-conflicts", "mpileaks"], 1),
        (["mpileaks", "wrong-variant-in-conflicts"], 1),
    ],
)
def test_audit_packages(pkgs, expected_returncode, mutable_config, mock_packages):
    """Sanity check ``spack audit packages`` to make sure it works."""
    audit("packages", *pkgs, fail_on_error=False)
    assert audit.returncode == expected_returncode


def test_audit_configs(mutable_config, mock_packages):
    """Sanity check ``spack audit packages`` to make sure it works."""
    output = audit("configs", fail_on_error=False)
    # The mock repository has virtuals without a default provider
    assert audit.returncode == 1
    assert "must have a default provider" in output


def test_audit_packages_https(mutable_config, mock_packages, monkeypatch):
    """Test audit packages-https with mocked network calls."""
    monkeypatch.setattr(spack.audit, "urlopen", lambda url: MockHTTPResponse(200, "OK"))

    # Without providing --all should fail
    audit("packages-https", fail_on_error=False)
    assert audit.returncode == 2

    # This uses http and should fail
    audit("packages-https", "test-dependency", fail_on_error=False)
    assert audit.returncode == 1

    # providing one or more package names with https should work
    audit("packages-https", "cmake", fail_on_error=True)
    assert audit.returncode == 0

    # providing one or more package names with https should work
    audit("packages-https", "cmake", "conflict", fail_on_error=True)
    assert audit.returncode == 0


@pytest.mark.parametrize("subcommand", [["packages"], ["packages-https", "--all"], ["externals"]])
def test_audit_fails_on_repository_that_cannot_be_constructed(
    subcommand, tmp_path, mutable_config, monkeypatch
):
    """Tests that package audits exit with an error when a configured repository cannot be
    constructed."""
    monkeypatch.setattr(spack.audit, "urlopen", lambda url: MockHTTPResponse(200, "OK"))
    repo_dir = tmp_path / "unsupported"
    (repo_dir / "packages").mkdir(parents=True)
    (repo_dir / "repo.yaml").write_text("repo:\n  namespace: unsupported\n  api: v99.0\n")
    mutable_config.set(
        "repos", {"builtin_mock": spack.paths.mock_packages_path, "unsupported": str(repo_dir)}
    )

    output = audit(*subcommand, fail_on_error=False)
    assert audit.returncode == 1
    assert "Package API v99.0 is not supported" in output


def test_audit_configs_skips_the_default_provider_check(mutable_config, mock_packages):
    """Tests that virtuals without a default provider, which the mock repository has, are not
    reported when the check is skipped, and that the output shows what was skipped.
    """
    output = audit("configs", "--skip", "default-providers", "--skip", "missing-package-py")
    assert output.splitlines() == [
        "CFG-COMPILER: passed",
        "CFG-PACKAGES: passed (skipped: default-providers)",
        "CFG-REPOS: skipped",
    ]


def test_audit_packages_skips_only_the_selected_check(mutable_config, mock_packages):
    """Tests that the other checks of the same tag still report errors."""
    args = ["--skip", "placeholder-maintainers", "wrong-variant-in-conflicts"]
    output = audit("packages", *args, fail_on_error=False)
    assert audit.returncode == 1
    assert "PKG-DIRECTIVES: 1 issue found (skipped: placeholder-maintainers)" in output


def test_audit_skip_rejects_unknown_checks(mutable_config, mock_packages):
    """Tests that a misspelled ID is an error showing the valid ones, and that no check runs."""
    output = audit("configs", "--skip", "defualt-providers", fail_on_error=False)
    assert audit.returncode == 2
    assert "default-providers" in output
    assert "CFG-PACKAGES" not in output


def test_audit_prints_the_results_of_all_tags(mutable_config, mock_packages):
    """Tests that the errors of a tag do not hide the results of the tags that follow."""
    output = audit("packages", "wrong-variant-in-conflicts", fail_on_error=False)
    assert audit.returncode == 1
    assert "PKG-DIRECTIVES: 1 issue found" in output
    assert "PKG-PROPERTIES: 2 issues found" in output
