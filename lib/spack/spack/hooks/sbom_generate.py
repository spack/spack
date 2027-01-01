# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Generate a Software Bill of Materials (SBOM) for each Spack installation."""

import os
import time
import urllib.parse

import spack.error
import spack.store
import spack.util.spack_json as sjson
from spack.util import tty


def get_license(pkg):
    if not pkg:
        return None

    license_data = getattr(pkg, "licenses", None)

    if not license_data:
        return None

    licenses = [lic for when, lic in license_data.items() if pkg.spec.satisfies(when)]

    return " OR ".join(licenses) if licenses else None


def get_supplier(pkg):
    supplier = getattr(pkg, "supplier", None)
    if supplier is not None:
        # SPDX 2.3 section 7.5 requires a named person or organization. Don't
        # guess the type of a bare name or replace it with the git namespace.
        if not isinstance(supplier, str) or "\n" in supplier or "\r" in supplier:
            return None
        kind, _, name = supplier.partition(":")
        name = name.strip()
        if kind not in ("Person", "Organization") or not name:
            return None
        if name.startswith("(") and name.endswith(")"):  # email without a name
            return None
        return f"{kind}: {name}"

    git_url = getattr(pkg, "git", None)
    if git_url:
        path = None

        # Support SCP-style SSH remotes such as git@host:owner/repo.git.
        if git_url.startswith("git@") and ":" in git_url:
            path = git_url.split(":", 1)[1]
        else:
            path = urllib.parse.urlparse(git_url).path

        parts = [part for part in path.split("/") if part]
        if len(parts) >= 2:
            namespace = "/".join(parts[:-1])
            return f"Organization: {namespace}"

    return None


def get_checksums(spec):
    checksums = []

    # Get SHA256 from version metadata if available
    version_metadata = getattr(spec.package, "versions", {})
    vmeta = version_metadata.get(spec.version) or {}
    sha256 = vmeta.get("sha256", None)
    if sha256:
        checksums.append({"algorithm": "SHA256", "checksumValue": sha256})

    # Also include git commit SHA1 when available
    git_commit = get_git_commit(spec)
    if git_commit:
        checksums.append({"algorithm": "SHA1", "checksumValue": git_commit})

    return checksums


def get_git_commit(spec):
    pkg = spec.package

    if "commit" in spec.variants:
        return spec.variants["commit"].value

    if getattr(spec.version, "commit_sha", None):
        return spec.version.commit_sha

    version_metadata = getattr(pkg, "versions", {})
    vmeta = version_metadata.get(spec.version) or {}
    return vmeta.get("commit")


def get_download_location(spec):
    pkg = spec.package

    # Versions resolved via a git ref (a plain git version, or a "normal" version pinned
    # to a commit/tag/branch) don't have a URL that url_for_version() can compute: that
    # method is only meaningful for versions with a package-supplied url/urls scheme, and
    # some packages' custom url_for_version() implementations assume purely numeric version
    # components and raise arbitrary exceptions (not just NoURLError) when handed one of
    # these. Go straight to the git remote for those instead of calling url_for_version().
    # See https://github.com/spack/spack/issues/52864.
    if not pkg.needs_commit(spec.version):
        try:
            return str(pkg.url_for_version(spec.version))
        except spack.error.NoURLError:
            pass

    git_url = pkg.version_or_package_attr("git", spec.version, default=None)
    if git_url and pkg.needs_commit(spec.version):
        return str(git_url)

    return None


def generate_external_refs(spec):
    """Generate external references for a spec.

    Args:
        spec: The package spec

    Returns:
        A list of external references in JSON format.

    Note: Only PackageURL (PURL) is currently supported.
    """

    # SPDX Specification v3.0.1
    # Annex E
    # Package URL specification v1 (Normative)
    # How to produce and consume purl data
    # spdx.github.io/spdx-spec/v3.0.1/annexes/pkg-url-specification

    scheme = "pkg:"

    # This is our unique name registered with the PURL spec
    # https://github.com/package-url/purl-spec
    type = "spack"

    # E.4.3 Rules for namespace
    # Abstract specs may not have a namespace
    namespace = urllib.parse.quote(spec.namespace.lstrip("/").rstrip("/").encode("utf-8"))

    # E.4.4 Rules for name
    name = urllib.parse.quote(spec.name.encode("utf-8"))

    # E.4.5 Rules for version
    # If this is a git SHA, the PURL will be conformant but unlikely to be
    # in any vulnerability database.
    version = "@" + urllib.parse.quote(str(spec.version).encode("utf-8"))

    # E.4.6 Rules for qualifiers
    # E.6 Known qualifiers key/value pairs
    #  'checksum' is a known qualifier, so name it 'daghash'.
    qualifier = f"?daghash={spec.dag_hash()}"

    # 'referenceCategory' was removed from the spec in v3.0.1
    # Since spack advertises support for 2.3, it is added here.
    # https://spdx.github.io/spdx-spec/v2.3.1/external-repository-identifiers/
    return [
        {
            "referenceCategory": "PACKAGE-MANAGER",
            "referenceType": "purl",
            "referenceLocator": f"{scheme}{type}/{namespace}/{name}{version}{qualifier}",  # noqa: E501
        }
    ]


def make_spdx_2_3_package_entry(spec):
    pkg = getattr(spec, "package", None)
    return {
        "SPDXID": f"SPDXRef-PACKAGE-{spec.name}-{spec.version}",
        "name": spec.name,
        "versionInfo": str(spec.version),
        "supplier": get_supplier(pkg) or "NOASSERTION",
        "downloadLocation": get_download_location(spec) or "NOASSERTION",
        "filesAnalyzed": False,
        "licenseDeclared": get_license(pkg) or "NOASSERTION",
        "licenseConcluded": "NOASSERTION",
        "checksums": get_checksums(spec),
        "externalRefs": generate_external_refs(spec),
    }


def sbom_path(spec, sbom_type="spdx-2.3"):
    """Return the path to an SBOM file for a spec.

    Args:
        spec: The package spec
        sbom_type: The type of SBOM (default: spdx-2.3)

    Returns:
        Path to the SBOM file
    """
    sbom_dir = os.path.join(spack.store.STORE.layout.metadata_path(spec), "sbom")
    return os.path.join(sbom_dir, f"{sbom_type}.json")


# SPDX 2.3 Generation
def generate_spdx_2_3(spec):

    if spec.external:
        return

    # Document information
    t = time.gmtime()
    created_time = time.strftime("%Y-%m-%dT%H:%M:%SZ", t)

    # Create path and dir for sbom
    path = sbom_path(spec, "spdx-2.3")
    os.makedirs(os.path.dirname(path), exist_ok=True)

    unique_str = f"{spec.name}-{spec.version}-{spec.dag_hash()}"
    document_namespace = f"https://spack.io/sbom/{spec.dag_hash()}"

    # Package entry for each installation.
    # Represents the top-level component in the SBOM (the package being installed).
    pkg_entry = make_spdx_2_3_package_entry(spec)

    # Package entry for each dependency in the concretized DAG.
    # Each dependency becomes its own entry, linked to the top-level component.
    deps = []
    relationships = [
        {
            "spdxElementId": "SPDXRef-DOCUMENT",
            "relationshipType": "DESCRIBES",
            "relatedSpdxElement": f"SPDXRef-PACKAGE-{spec.name}-{spec.version}",
        }
    ]

    for dep in spec.traverse(root=False, deptype="all"):
        dep_entry = make_spdx_2_3_package_entry(dep)
        deps.append(dep_entry)

        relationships.append(
            {
                "spdxElementId": f"SPDXRef-PACKAGE-{spec.name}-{str(spec.version)}",
                "relationshipType": "CONTAINS",
                "relatedSpdxElement": dep_entry["SPDXID"],
            }
        )

    # Compose SPDX document
    sbom = {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "documentNamespace": document_namespace,
        "creationInfo": {
            "created": created_time,
            "creators": ["Organization: Spack Project", "Tool: Spack"],
        },
        "name": unique_str,
        "packages": [pkg_entry] + deps,
        "relationships": relationships,
    }

    # Write to SBOM file
    with open(path, "w", encoding="utf-8") as f:
        sjson.dump(sbom, f)
    tty.debug(f"[SBOM] Wrote SPDX 2.3 SBOM to {path}")


# Call SBOM generation in post-install hook
def post_install(spec, explicit=None):
    generate_spdx_2_3(spec)
