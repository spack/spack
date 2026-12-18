# Spack Extract-Patch Command

The `spack extract-patch` command generates a patch file from modifications made to a developed package's source code and optionally adds the patch directive to the package.py file.

## Overview

When you use `spack develop` to work on a package's source code locally, you may want to extract your changes as a patch that can be applied to the package. The `extract-patch` command automates this process by capturing uncommitted changes and creating a properly formatted patch file.

## Requirements

- An active Spack environment
- A package that has been added and concretized in the environment
- A package that has been set to develop mode with `spack develop`
- **The package source MUST be a git repository**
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
2. Use the concretized version for the patch (e.g., `@1.2.3`)
3. Add a `patch()` directive to the package.py file
4. Automatically overwrite existing patches for the same version if they exist

### Command Options

```bash
spack extract-patch [OPTIONS] PACKAGE
```

**Options:**
- `-o OUTPUT, --output OUTPUT`: Specify the output patch filename (default: auto-generated based on package name and git SHA)
- `-A VERSION`: Specify which version to apply the patch to:
  - **Explicit version**: e.g., `-A develop`, `-A 1.2.3`, `-A 2026.12.04`
  - **`.next`**: Auto-detect and generate next version (CalVer or semantic)
- `--no-update-package`: Don't automatically add the patch directive to package.py
- `--force`: With `-A=.next`, error if current commit matches existing version (default is to use that version)

## Version Inference

The command uses the following logic to determine which version the patch applies to:

### Default Behavior (No `-A` flag)

Uses the **concretized version** from the environment. If you're developing `mypackage@1.2.3`, the patch applies to `@1.2.3`.

```bash
spack add mypackage@1.2.3
spack concretize
spack develop mypackage@1.2.3
# Make changes...
spack extract-patch mypackage
# Result: patch("mypackage-abc123.patch", when="@1.2.3")
```

### With `-A <explicit-version>`

Override the version inference with an explicit version string:

```bash
spack extract-patch -A develop mypackage
# Result: patch("mypackage-abc123.patch", when="@develop")
```

This is useful when:
- You want to apply a patch to a branch version like `@develop` even though you're developing a tagged version
- You need to explicitly control which version gets the patch
- You're testing a fix that should apply to multiple versions

### With `-A .next`

**Auto-detects** whether to use CalVer or semantic versioning based on existing versions:
- If latest numeric version is CalVer format (YYYY.MM.DD) → generates CalVer
- If only branch versions exist (`@develop`) → generates CalVer  
- Otherwise → generates semantic version using x.y.z.t logic:
  - `1.2` → `1.2.0.1`
  - `1.2.3` → `1.2.3.1`
  - `1.2.3.1` → `1.2.3.2`

**CalVer detection rules**:
- First component: 1900 ≤ YYYY ≤ 2100
- Second component: 1 ≤ MM ≤ 12
- Third component (if present): 1 ≤ DD ≤ 31
- Accepts both `2026.01.12` (zero-padded) and `2026.1.12` (non-padded)
- Always generates **zero-padded** output for consistency

**Smart behavior**: If your current commit **matches an existing version's commit**, the command will use that existing version instead of creating a new one:

```bash
# Scenario 1: On a NEW commit (not in package.py)
spack add mypackage@1.2.3
spack concretize
spack develop mypackage@1.2.3
# Move to new commit...
git commit -am "some fix"
# Make uncommitted changes...
spack extract-patch -A .next mypackage
# Result: patch("mypackage-abc123.patch", when="@1.2.3.1")
# Also prints: version("1.2.3.1", commit="abc123...")

# Scenario 2: On EXISTING version's commit
spack add mypackage@1.2.3
spack concretize
spack develop mypackage@1.2.3
# Make uncommitted changes (but DON'T commit)...
spack extract-patch -A .next mypackage
# Output: "Warning: Current commit matches existing version @1.2.3"
# Result: patch("mypackage-def456.patch", when="@1.2.3")  <-- Uses existing version!
```

To force an error when on an existing version's commit, use `--force`:

```bash
spack extract-patch -A .next --force mypackage
# Error: Current commit matches existing version @1.2.3. Cannot use --force...
```

**Note**: When a new version is created, you must manually add the `version()` directive that the command prints.

This is useful for:
- Creating a patch version when you've moved beyond a tagged release
- Maintaining a series of incremental fixes
- Working with git-based packages where you need a new version for each commit

### Explicit CalVer Version

If you want to use a specific CalVer version without auto-detection, just specify it explicitly:

```bash
spack extract-patch -A 2026.12.04 mypackage
# Result: patch("mypackage-abc123.patch", when="@2026.12.04")
```

**Note**: If the CalVer already exists for a different commit, you'll need to use a different version (e.g., `2026.12.04.1`) or let `-A .next` handle the increment automatically.

## Automatic Overwrite Behavior

The command **automatically overwrites existing patches** for the same version. No special flag is needed.

```bash
# First time - creates patch
spack extract-patch mypackage
# Output: Created patch("mypackage-abc123.patch", when="@1.2.3")

# Make more changes to the same version
# Second time - overwrites the existing patch
spack extract-patch mypackage
# Output: Updated patch("mypackage-abc123.patch", when="@1.2.3")
```

If a patch directive exists for the version, the patch file is automatically updated. This makes iterative development straightforward - just keep editing and re-extracting.

## Removing Patches When No Changes Exist

If you run `extract-patch` when there are **no uncommitted changes** and a patch **already exists** for the version:

```bash
# Patch exists but no uncommitted changes
spack extract-patch mypackage
```

The command will:
1. Remove the patch directive from package.py
2. Delete the patch file
3. Report the cleanup

This helps keep package.py clean when patches are no longer needed.

## Examples

### Example 1: Basic patch extraction

```bash
# Create environment and develop the package
spack env create debug-zlib
spack env activate debug-zlib
spack add zlib@1.2.11
spack concretize
spack develop zlib@1.2.11

# Make your changes (uncommitted only)
cd $(spack location -p zlib)
vim deflate.c  # Fix the bug
git diff  # Review your changes

# Extract the patch
spack extract-patch zlib
```

Output:
```
==> Extracting patch from /path/to/zlib
==> Using concretized version: 1.2.11
==> Generating patch from uncommitted changes
==> Patch file created: /path/to/spack/var/spack/repos/builtin/packages/zlib/zlib-a1b2c3d4.patch
==> Added patch directive to package.py for @1.2.11

Done! Next steps:
  1. Review the patch file
  2. Test the patch by installing the package
  3. Commit the patch and package.py changes
```

Result in package.py:
```python
patch("zlib-a1b2c3d4.patch", when="@1.2.11")
```

### Example 2: Using `.next` for incremented version

```bash
spack add mylib@2.3
spack concretize
spack develop mylib@2.3
cd $(spack location -p mylib)

# Make changes
vim src/core.c

# Extract patch with auto-incremented version
spack extract-patch -A .next mylib
```

Output:
```
==> Extracting patch from /path/to/mylib
==> Generated next version: 2.3.0.1
==> Patch file created: /path/to/mylib/mylib-b2c3d4e5.patch
==> Added patch directive to package.py for @2.3.0.1
==> Warning: You need to manually add the version entry:
    version("2.3.0.1", commit="b2c3d4e5...")

Done! Next steps:
  1. Review the patch file
  2. Add the version entry to package.py
  3. Test the patch by installing the package
  4. Commit the patch and package.py changes
```

Result in package.py (you must add the version line manually):
```python
version("2.3.0.1", commit="b2c3d4e5...")  # Add this manually
patch("mylib-b2c3d4e5.patch", when="@2.3.0.1")
```

### Example 3: Using `.calver` for calendar versioning

```bash
spack add mylib@develop
spack concretize
spack develop mylib@develop
cd $(spack location -p mylib)

# Make changes
vim src/main.c

# Extract patch with calendar version
spack extract-patch -A .calver mylib
```

Output (assuming today is 2026-12-04):
```
==> Extracting patch from /path/to/mylib
==> Generated calver: 2026.12.04
==> Patch file created: /path/to/mylib/mylib-c3d4e5f6.patch
==> Added patch directive to package.py for @2026.12.04
==> Warning: You need to manually add the version entry:
    version("2026.12.04", commit="c3d4e5f6...")
```

Result in package.py (you must add the version line manually):
```python
version("2026.12.04", commit="c3d4e5f6...")  # Add this manually
patch("mylib-c3d4e5f6.patch", when="@2026.12.04")
```

### Example 4: Explicit version override

```bash
# You're developing @1.1 but want the patch to apply to @develop
spack add mylib@1.1
spack concretize
spack develop mylib@1.1
cd $(spack location -p mylib)
vim src/main.c

spack extract-patch -A develop mylib
```

Result in package.py:
```python
patch("mylib-abc123.patch", when="@develop")
```

### Example 5: Iterating on a patch

```bash
# First extraction
spack extract-patch mylib
# Creates: patch("mylib-abc123.patch", when="@1.2.3")

# Make more changes
cd $(spack location -p mylib)
vim src/core.c

# Extract again - automatically overwrites
spack extract-patch mylib
# Updates: patch("mylib-abc123.patch", when="@1.2.3")
```

No special flag needed - the existing patch is automatically overwritten.

### Example 6: Custom patch filename

```bash
spack extract-patch -o fix-memory-leak.patch zlib
```

Result:
```python
patch("fix-memory-leak.patch", when="@1.2.11")
```

**Important `-o` behavior:**

The `-o` flag **always controls the filename** and is never ignored:

1. **New filename** (doesn't exist in package.py): Creates a new patch directive
   ```bash
   # Existing: patch("old-fix.patch", when="@1.0")
   spack extract-patch -o new-fix.patch mylib
   # Result: TWO patches for @1.0
   #   patch("old-fix.patch", when="@1.0")
   #   patch("new-fix.patch", when="@1.0")  <-- new
   ```

2. **Existing filename + no `-A` flag**: Overwrites that patch file
   ```bash
   # Existing: patch("my-fix.patch", when="@1.0")
   spack extract-patch -o my-fix.patch mylib
   # Result: Overwrites my-fix.patch content
   ```

3. **Existing filename + `-A` flag**: **ERROR**
   ```bash
   # Existing: patch("my-fix.patch", when="@1.0")
   spack extract-patch -o my-fix.patch -A 1.1 mylib
   # ERROR: Cannot use -o with -A when filename matches existing patch
   ```
   
   This prevents accidentally creating a new version that uses the same 
   patch file as an existing version. Use a different filename instead:
   ```bash
   spack extract-patch -o my-fix-v2.patch -A 1.1 mylib
   ```

### Example 7: Extract without updating package.py

```bash
spack extract-patch --no-update-package zlib
```

The patch file is created, but package.py is not modified. You'll see:
```
Add to package.py: patch("zlib-def456.patch", when="@1.2.11")
```

## Warnings and Error Handling

### Wrong Commit Warning

If you're developing a version but on a different commit than expected:

```bash
spack extract-patch mylib
```

Output:
```
==> Warning: You are developing @1.2.3 but on a different commit than expected.
Expected commit: abc123
Current commit: def456
Consider using -A=.next to create a new version
```

This helps you catch situations where you've moved beyond the version's commit.

### Git Requirement

If the source directory is not a git repository:

```bash
spack extract-patch mylib
```

Output:
```
Error: Source directory /path/to/mylib is not a git repository.
       extract-patch requires git-based package source.
```

**Solution**: Initialize git in the source directory or use `spack develop` without `--no-clone`.

### No Concretized Spec

If the package hasn't been concretized:

```bash
spack extract-patch mylib
```

Output:
```
Error: Cannot infer version without concretized spec
```

**Solution**: Run `spack add mylib@version` and `spack concretize` before extracting.

### No Uncommitted Changes

If there are no uncommitted changes and no existing patch:

```bash
spack extract-patch mylib
```

Output:
```
==> Warning: No uncommitted changes found
```

## Workflow Examples

### Workflow 1: Simple bug fix

```bash
# 1. Create environment and develop the package
spack env create fix-bug
spack env activate fix-bug
spack add zlib@1.2.11
spack concretize
spack develop zlib@1.2.11

# 2. Make your changes (uncommitted only)
cd $(spack location -p zlib)
vim deflate.c  # Fix the bug
git diff  # Review your changes

# 3. Extract the patch
spack extract-patch zlib

# 4. Test the patch
spack install zlib

# 5. Commit your changes
cd /path/to/spack
git add var/spack/repos/builtin/packages/zlib/
git commit -m "zlib: add patch to fix memory leak in deflate"

# 6. Submit PR
gh pr create
```

### Workflow 2: Creating a new patch version

```bash
# 1. Create environment and develop the package
spack env create new-version
spack env activate new-version
spack add mylib@2.3
spack concretize
spack develop mylib@2.3

# 2. Make changes
cd $(spack location -p mylib)
vim src/core.c

# 3. Extract patch with incremented version
spack extract-patch -A .next mylib
# Output tells you: version("2.3.0.1", commit="abc123...")

# 4. Add the version to package.py
cd /path/to/spack/var/spack/repos/builtin/packages/mylib
vim package.py
# Add: version("2.3.0.1", commit="abc123...")

# 5. Test the new version
spack install mylib@2.3.0.1

# 6. Commit everything
git add .
git commit -m "mylib: add v2.3.0.1 with bug fix patch"

# 7. Submit PR
gh pr create
```

### Workflow 3: Calendar-versioned snapshot

```bash
# 1. Develop from main/develop branch
spack env create snapshot
spack env activate snapshot
spack add mylib@develop
spack concretize
spack develop mylib@develop

# 2. Make changes
cd $(spack location -p mylib)
vim src/main.c

# 3. Extract with calendar version
spack extract-patch -A .calver mylib
# Output (2026-12-04): version("2026.12.04", commit="...")

# 4. Add version and test
cd /path/to/spack/var/spack/repos/builtin/packages/mylib
vim package.py
# Add version line
spack install mylib@2026.12.04

# 5. Commit and submit
git add .
git commit -m "mylib: add 2026.12.04 snapshot with fixes"
gh pr create
```

### Workflow 4: Iterative patch development

```bash
# 1. Set up environment
spack env create iterative
spack env activate iterative
spack add mylib@1.5
spack concretize
spack develop mylib@1.5

# 2. First iteration
cd $(spack location -p mylib)
vim src/api.c
spack extract-patch mylib
spack install mylib@1.5  # Test

# 3. Second iteration - fix doesn't work, need more changes
vim src/api.c
vim src/helpers.c
spack extract-patch mylib  # Automatically overwrites
spack install mylib@1.5  # Test again

# 4. Third iteration - almost there
vim src/api.c
spack extract-patch mylib  # Overwrites again
spack install mylib@1.5  # Test

# 5. Done - commit the final patch
cd /path/to/spack
git add .
git commit -m "mylib: fix API stability issue"
```

## Git-Based Sources and Attributes

### Packages without `git` attribute

If you use `-A` with a package that doesn't have a `git = "..."` attribute in package.py, the command will automatically add it:

```python
# Before
class Mylib(Package):
    homepage = "http://example.com"
    url = "http://example.com/mylib-1.0.tar.gz"
    
    version("1.0", sha256="...")

# After spack extract-patch -A .next mylib
class Mylib(Package):
    homepage = "http://example.com"
    url = "http://example.com/mylib-1.0.tar.gz"
    git = "https://github.com/example/mylib.git"  # Added automatically
    
    version("1.0", sha256="...")
    version("1.0.0.1", commit="abc123")  # You add this
    patch("mylib-abc123.patch", when="@1.0.0.1")
```

The `git` URL is extracted from the source directory's `git remote origin`.

## Notes

- The source directory must be a git repository
- Only uncommitted changes are captured by `git diff HEAD`
- The patch file is placed in the package's directory alongside package.py
- The generated patch filename includes a hash to avoid collisions
- Existing patches for the same version are automatically overwritten
- When a new version is needed (with `-A .next` or `-A .calver`), you must manually add the `version()` directive
- The command warns you when you're on a different commit than expected for a version
- Patches are removed automatically if you re-run the command with no uncommitted changes

## Troubleshooting

**"Package 'X' is not in the environment's develop specs"**
- Solution: Run `spack add X@version`, `spack concretize`, then `spack develop X@version`

**"Cannot infer version without concretized spec"**
- Solution: The environment must have a concretized spec for the package. Run `spack add X@version` and `spack concretize` before developing

**"No uncommitted changes found in the source directory"**
- Solution: Make some changes to the source files before running extract-patch. Only uncommitted changes (shown by `git diff HEAD`) are captured.

**"Source directory is not a git repository"**
- Solution: The source directory must be initialized as a git repo. If using `spack develop` without `--no-clone`, this is automatic. For manual development, run `git init` in the source directory.

**Patch directive not found when trying to overwrite**
- The command automatically finds and overwrites existing patches. If you're getting unexpected behavior, check that the version matches exactly (e.g., `@1.2.3` vs `@1.2.3.1`).

**Calendar version already exists but generates .1 suffix unexpectedly**
- This happens when the existing calver is associated with a different git commit. The command increments to avoid conflicts. If this is not desired, use `-A <explicit-version>` instead.
