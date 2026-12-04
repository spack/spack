# Spack Extract-Patch Command

The `spack extract-patch` command generates a patch file from modifications made to a developed package's source code and optionally adds the patch directive to the package.py file.

## Overview

When you use `spack develop` to work on a package's source code locally, you may want to extract your changes as a patch that can be applied to the package. The `extract-patch` command automates this process.

## Requirements

- An active Spack environment
- A package that has been added and concretized in the environment
- A package that has been set to develop mode with `spack develop`
- The package source must be a git repository (for git-based packages)
- Uncommitted changes in the developed package's source directory

## Usage

### Basic Usage

```bash
# First, add and develop a package
spack add mypackage@1.2.3
spack concretize
spack develop mypackage@1.2.3

# Make modifications to the source code
cd $(spack location -p mypackage)
# ... edit files ...

# Extract the patch
spack extract-patch mypackage
```

This will:
1. Generate a patch file in the package's directory (e.g., `mypackage-a1b2c3d4.patch`)
2. Infer the appropriate version for the patch based on package type and git state
3. Add a `patch()` directive to the package.py file
4. For git-based packages that moved to a new commit, notify you to add a new `version()` directive

### Command Options

```bash
spack extract-patch [OPTIONS] PACKAGE
```

**Options:**
- `-o OUTPUT, --output OUTPUT`: Specify the output patch filename (default: auto-generated based on package name and git SHA)
- `-A VERSION, --apply-for-version VERSION`: Explicitly specify which version to apply the patch to (overrides automatic inference)
- `--overwrite`: Overwrite an existing patch file for this version (errors if no existing patch found)
- `--no-update-package`: Don't automatically add the patch directive to package.py

### Examples

#### Example 1: Git-based package at same commit

```bash
spack add zlib@1.2.11
spack concretize
spack develop zlib@1.2.11
cd $(spack location -p zlib)
# Make changes to source files (uncommitted changes only)
vim deflate.c
spack extract-patch zlib
```

Output (still at v1.2.11 commit):
```
==> Extracting patch from /path/to/zlib
==> Generating patch file: zlib-a1b2c3d4.patch
==> Patch file created: /path/to/spack/var/spack/repos/builtin/packages/zlib/zlib-a1b2c3d4.patch
==> Inferred version for patch: 1.2.11 (when clause: @1.2.11)
==> Updated /path/to/spack/var/spack/repos/builtin/packages/zlib/package.py with patch directive
==> Successfully added patch directive to package.py

Done! Next steps:
  1. Review the patch file
  2. Test the patch by installing the package
  3. Commit the patch and package.py changes
```

Result in package.py:
```python
patch("zlib-a1b2c3d4.patch", when="@1.2.11")
```

#### Example 2: Git-based package moved to new commit

```bash
spack add mylib@1.5
spack concretize
spack develop mylib@1.5
cd $(spack location -p mylib)
# Commit a fix on top of v1.5
vim src/core.c
git add .
git commit -m "Fix segfault in core"
# Then make additional uncommitted changes
vim src/core.c
spack extract-patch mylib
```

Output (moved beyond v1.5 commit):
```
==> Extracting patch from /path/to/mylib
==> Generating patch file: mylib-b2c3d4e5.patch
==> Patch file created: /path/to/spack/packages/mylib/mylib-b2c3d4e5.patch
==> Inferred version for patch: 1.5.1 (when clause: @1.5.1)
==> New version entry needed: version("1.5.1", commit="b2c3d4e5f6...")
==> Updated /path/to/spack/packages/mylib/package.py with patch directive
==> Successfully added patch directive to package.py
==> Warning: You need to manually add the version entry:
    version("1.5.1", commit="b2c3d4e5f6...")

Done! Next steps:
  1. Review the patch file
  2. Add the new version() entry to package.py
  3. Test the patch by installing the package
  4. Commit the patch and package.py changes
```

Result in package.py (you must manually add the version line):
```python
version("1.5.1", commit="b2c3d4e5f6...")  # Add this manually
patch("mylib-b2c3d4e5.patch", when="@1.5.1")
```

#### Example 3: URL-based package

```bash
spack add urlpkg@2.0
spack concretize
spack develop urlpkg@2.0
cd $(spack location -p urlpkg)
# Make changes (using git for local development even though package uses url)
vim main.c
spack extract-patch urlpkg
```

Output (URL-based package):
```
==> Extracting patch from /path/to/urlpkg
==> Generating patch file: urlpkg-c3d4e5f6.patch
==> Patch file created: /path/to/spack/packages/urlpkg/urlpkg-c3d4e5f6.patch
==> Inferred version for patch: 2.0 (when clause: @2.0)
==> Updated /path/to/spack/packages/urlpkg/package.py with patch directive
==> Successfully added patch directive to package.py
```

Result in package.py (uses concretized version directly):
```python
patch("urlpkg-c3d4e5f6.patch", when="@2.0")
```

#### Example 4: Extract patch with custom filename

```bash
spack extract-patch -o fix-memory-leak.patch zlib
```

#### Example 5: Override version with --apply-for-version

```bash
# You're developing @1.1 but want the patch to apply to @develop
spack add mylib@1.1
spack concretize
spack develop mylib@1.1
cd $(spack location -p mylib)
vim src/main.c
spack extract-patch --apply-for-version develop mylib
```

Result in package.py (patch forced to @develop regardless of inference):
```python
patch("mylib-abc123.patch", when="@develop")
```

This is useful when:
- You want to apply a patch to a branch version like `@develop` even though you're developing a tagged version
- You need to explicitly control which version gets the patch
- You're testing a fix that should apply to multiple versions

#### Example 6: Overwrite an existing patch

```bash
# Package already has: patch("mfem-dev-fix.patch", when="@develop")
# You've made more changes and want to update that patch
spack add mfem@develop
spack concretize
spack develop mfem@develop
cd $(spack location -p mfem)
# Make additional changes
vim src/file.cpp
# Overwrite the existing patch file
spack extract-patch --overwrite mfem
```

This will:
- Find the existing patch file for `@develop` (e.g., `mfem-dev-fix.patch`)
- Overwrite it with the new patch content
- **Not** add a new patch directive (the existing one is kept)

Use this when:
- Iterating on a patch - making incremental improvements
- The patch already exists in package.py but needs updating
- You want to keep the same patch filename

**Error case**: If no patch exists for the version, `--overwrite` will error:
```bash
spack extract-patch --overwrite mylib  # No existing patch for inferred version
# Error: No existing patch found for version 1.2.3.
#        Use without --overwrite to create a new patch.
```

#### Example 7: Extract patch without updating package.py

```bash
spack extract-patch --no-update-package zlib
```

## Version Inference

The command automatically infers which version the patch should apply to based on the package type and git state:

### For Git-Based Packages (packages with `git = "..."` attribute)

The logic depends on whether you're still at the same commit as the developed version:

#### Case 1: Developing a branch version (`@develop`, `@main`)
The patch applies directly to that branch:
```python
# Developing mylib@develop
patch("mylib-abc123.patch", when="@develop")
```

#### Case 2: Still at the same commit as the developed version
If the current HEAD matches the commit for the version you're developing, the patch applies to that version:
```python
# Developing zlib@1.2.11, still at v1.2.11 commit
patch("zlib-def456.patch", when="@1.2.11")
```

#### Case 3: Moved to a new commit beyond the developed version
If you've committed changes on top of the developed version, an incremented version is created:

- `x.y` → `x.y.0.1` (e.g., `1.2` → `1.2.0.1`)
- `x.y.z` → `x.y.z.1` (e.g., `1.2.3` → `1.2.3.1`)
- `x.y.z.t` → `x.y.z.{t+1}` (e.g., `1.2.3.1` → `1.2.3.2`)

```python
# Developing mylib@1.5, moved to new commit abc123
version("1.5.1", commit="abc123...")  # You must add this manually
patch("mylib-def456.patch", when="@1.5.1")
```

**Important**: When a new version is needed, the command will tell you the exact `version()` directive to add manually.

### For URL-Based Packages (packages with `url = "..."` attribute)

The patch applies directly to the concretized version being developed, with no increment:
```python
# Developing urlpkg@2.0 (URL-based)
patch("urlpkg-abc123.patch", when="@2.0")
```

This applies even if you're using git for local development—the package type determines the behavior, not whether the source directory is a git repository.

## How It Works

1. **Validation**: Checks that the package is in the environment's develop specs and has a concretized spec
2. **Package Type Detection**: Determines if the package is git-based (`git = "..."`) or URL-based (`url = "..."`)
3. **Git Diff**: Runs `git diff HEAD` in the source directory to capture uncommitted changes
4. **Version Inference**: 
   - For git-based packages: Compares current commit with the developed version's commit
   - For URL-based packages: Uses the concretized version directly
5. **Patch Generation**: Writes the diff to a .patch file in the package's directory
6. **Package Update**: (Optional) Adds a `patch()` directive to package.py
7. **Version Notification**: If a new version entry is needed, prints the `version()` directive to add

## Generated Package.py Entry

The command adds a line like this to your package.py:

```python
patch("mypackage-a1b2c3d4.patch", when="@1.2.3.1")
```

The patch directive is inserted in a sensible location:
- After existing `patch()` directives if present
- After `version()` or `depends_on()` directives otherwise
- After the class definition as a fallback

## Workflow Examples

### Workflow 1: Simple patch for git-based package (same commit)

```bash
# 1. Create environment and develop the package
spack env create debug-zlib
spack env activate debug-zlib
spack add zlib@1.2.11
spack concretize
spack develop zlib@1.2.11

# 2. Make your changes (uncommitted only)
cd $(spack location -p zlib)
vim deflate.c  # Fix the bug
git diff  # Review your changes

# 3. Extract the patch
spack extract-patch zlib
# Output: patch applies to @1.2.11

# 4. Test the patch
spack install zlib

# 5. Commit your changes
cd /path/to/spack
git add var/spack/repos/builtin/packages/zlib/
git commit -m "zlib: add patch to fix memory leak in deflate"

# 6. Submit PR
gh pr create
```

### Workflow 2: Patch after new commits (requires new version)

```bash
# 1. Create environment and develop the package
spack env create fix-mylib
spack env activate fix-mylib
spack add mylib@2.3
spack concretize
spack develop mylib@2.3

# 2. Make and commit your fixes
cd $(spack location -p mylib)
vim src/core.c
git add .
git commit -m "Fix critical bug"

# 3. Make additional uncommitted changes
vim src/core.c

# 4. Extract the patch
spack extract-patch mylib
# Output: 
#   Inferred version for patch: 2.3.1 (when clause: @2.3.1)
#   New version entry needed: version("2.3.1", commit="abc123...")
#   Warning: You need to manually add the version entry

# 5. Add the new version to package.py
cd /path/to/spack/var/spack/repos/builtin/packages/mylib
vim package.py
# Add: version("2.3.1", commit="abc123...")

# 6. Test the patch with the new version
spack install mylib@2.3.1

# 7. Commit everything
git add .
git commit -m "mylib: add v2.3.1 with critical bug fix patch"

# 8. Submit PR
gh pr create
```

### Workflow 3: Patch for URL-based package

```bash
# 1. Create environment and develop the package
spack env create patch-urlpkg
spack env activate patch-urlpkg
spack add urlpkg@1.0
spack concretize
spack develop urlpkg@1.0

# 2. Make changes (can use git locally even for URL packages)
cd $(spack location -p urlpkg)
vim main.c
git diff  # Review your changes

# 3. Extract the patch
spack extract-patch urlpkg
# Output: patch applies to @1.0 (no increment)

# 4. Test and commit
spack install urlpkg@1.0
cd /path/to/spack
git add var/spack/repos/builtin/packages/urlpkg/
git commit -m "urlpkg: add patch for v1.0"
gh pr create
```

## Notes

- The source directory must be a git repository (regardless of package type)
- Only uncommitted changes are captured by `git diff HEAD`
- The patch file is placed in the package's directory alongside package.py
- The generated patch filename includes a hash to avoid collisions
- For git-based packages, committed changes beyond the developed version trigger a new version increment
- URL-based packages always use the concretized version without increment
- When a new version is needed, you must manually add the `version()` directive to package.py

## Troubleshooting

**"Package 'X' is not in the environment's develop specs"**
- Solution: Run `spack add X@version`, `spack concretize`, then `spack develop X@version`

**"Cannot infer version without concretized spec"**
- Solution: The environment must have a concretized spec for the package. Run `spack add X@version` and `spack concretize` before developing

**"No uncommitted changes found in the source directory"**
- Solution: Make some changes to the source files before running extract-patch. Only uncommitted changes (shown by `git diff HEAD`) are captured.

**"Source directory is not a git repository"**
- Solution: The source directory must be initialized as a git repo, even for URL-based packages. If using `spack develop` without `--no-clone`, this is automatic. For manual development, run `git init` in the source directory.

## Understanding Package Types

### Git-Based Packages
Packages with `git = "..."` attribute fetch from a git repository. Version inference checks if you've moved beyond the developed commit.

```python
class Mylib(Package):
    git = "https://github.com/example/mylib.git"
    
    version("2.3", commit="abc123...")
    version("2.2", commit="def456...")
```

### URL-Based Packages
Packages with `url = "..."` attribute fetch from tarballs. Version inference uses the concretized version directly.

```python
class Urlpkg(Package):
    url = "https://example.com/urlpkg-1.0.tar.gz"
    
    version("1.0", sha256="...")
    version("1.1", sha256="...")
```

You can still use git for local development of URL-based packages—the package type, not the source directory, determines version increment behavior.
