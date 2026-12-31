# v1.3.0 (2026-12-31)

`v1.3.0` is a major feature release. The biggest change is that Spack now uses the
**XDG directory layout** by default. This means that Spack no longer writes into
its own prefix, and it splits what it used to put in `~/.spack` into standard config,
data, state, and cache locations. Migration is optional; old spack installations will
continue working as they are if you decide not to migrate. The XDG layout makes Spack
**installable with `pip`**. This and future versions will be released on PyPI in
addition to GitHub.

There's also a rewritten **`spack diff`** for comparing environments and specs, a new
**`deprecated()` directive** that lets packages say *why* something is deprecated along
with CVE identifiers and their severity, a **`fixes=` argument to `patch()`** that says
which of those problems a patch fixes, and Spack is now an official
**Package URL (PURL)** type, so security tools can identify Spack-built software.

## Major new features

1. **XDG directory layout**

   Before `v1.3`, Spack wrote into its own prefix (installs went in `$spack/opt/spack`,
   environments in `$spack/var/spack/environments`, etc.) and into `~/.spack`, which
   mixed configuration with caches, stages, and the bootstrap store. This made it hard
   to share one Spack instance among many users, and hard to package Spack for other
   package managers.

   Spack `v1.3` follows the
   [XDG base directory specification](https://specifications.freedesktop.org/basedir/latest/).
   A fresh clone of Spack writes nothing into `$spack`, so one instance can be shared
   read-only by many users, and each user gets their own config, data, state, and caches in
   standard locations:

   | Kind   | What                                                         | Default                |
   |--------|--------------------------------------------------------------|------------------------|
   | config | settings you write (the `user` scope)                        | `~/.config/spack`      |
   | data   | installs, environments, licenses, GPG keys, downloads, repos | `~/.local/share/spack` |
   | state  | bootstrap store, build and test stages                       | `~/.local/state/spack` |
   | cache  | misc cache; safe to delete at any time                       | `~/.cache/spack`       |

   Each location honors `SPACK_*_HOME` and `XDG_*_HOME` environment variables, and you
   can configure all of them with `config:locations`.

   See [the docs](https://spack.readthedocs.io/en/latest/configuration.html) and #52468
   for more details.

   **Existing instances keep working.** The first command you run after you `git pull`
   copies your config from `~/.spack` to `~/.config/spack`. When run interactively,
   Spack will ask to migrate environments, licenses, and GPG keys out of its prefix.
   If you say no (the default), it will keep using them where they are. Note that
   migration does not delete anything, and installs in particular are not moved.
   Spack tells you what it copied and where it lives when it migrates (#53442).

   If you decide not to migrate, you can run `spack migrate use-new-layout` to migrate
   later, and you can run `spack migrate undo` to revert.

   **Self-contained instances.** If you *want* a completely isolated Spack instance that
   writes only to its own prefix, clone Spack and run `spack isolate --self` (introduced
   in `v1.2`). We're trying to thread the needle between Spack as a standard, system-installed
   application and Spack as a completely project-owned tool. We think this allows us to
   satisfy both use cases.
   See [the docs](https://spack.readthedocs.io/en/latest/configuration.html#isolating-spack-instances)
   for more.

2. **`pip install spack`**

   You can now install Spack like any other Python tool:

   ```console
   pip install spack
   ```

   This installs the `spack` and `spack-python` commands.

   You can use your own `clingo` with `pip install spack[clingo]`; if you don't
   install it, we bootstrap our faster builds as usual (except on Windows, where
   `clingo` is always installed as a dependency).

   `pip` can't set up your shell for you, so if you want shell support (`spack env
   activate`, `spack load`, etc.), add this to your shell's startup file:

   ```sh
   . "$(spack location --spack-root)/share/spack/setup-env.sh"
   ```

   A few developer commands (`spack unit-test`, `spack style`, `spack --mock`) still
   need a git checkout, and cloning the repository is still fully supported. See #53492,
   #53520, #53521, and #53524.

3. **`spack diff` for environments and specs**

   `spack diff` can now compare two concrete environments (by name, directory, or
   lockfile), or two specs. It walks both DAGs together and prints only the nodes that
   differ, along with the input specs each node came from. This is useful in CI, e.g.
   to find out why a PR rebuilds more than you expected:

   ```console
   $ spack diff base/spack.lock pr/spack.lock

     before: base/spack.lock
     after:  pr/spack.lock

     -- Node differences -------------
     zlib-ng  (from libpng, libtiff)
         before: zlib-ng@2.3.3/nic37xs
         after:  zlib-ng@2.2.5/6jjbrpt
   ```

   You can also compare two specs, e.g. two installed builds of the same package, and
   `spack diff` will show you how they differ, node by node:

   ```console
   spack diff /qvle4ur /msml6ni
   ```

   By default, `spack diff` stops at the first node that differs along each path, so
   you see where a difference starts, not everything downstream of it. Use `--no-prune`
   to compare every node. It also reports input specs that were added, removed, or
   changed in `spack.yaml`, providers that changed, and packages whose only difference
   is the recipe. See #52756.

4. **Deprecations and fixes with reasons, severity, and CVEs**

   Packages can now use the `deprecated()` directive to mark versions (or entire
   packages) as deprecated. You have to give a reason, and you can also give a severity
   and labels like CVE identifiers. Patches can use the new `fixes=` argument to say
   which of those labels they fix:

   ```python
   class Openssl(Package):
       version("3.0.7", sha256="...")
       version("1.1.1t", sha256="...")

       deprecated("@1.1.1t", reason="vuln", severity="high", labels=["CVE-2023-0286"])
       patch("cve-2023-0286.patch", when="@1.1.1t", fixes=["CVE-2023-0286"])
   ```

   A spec with the patch applied isn't refused for the labels it fixes, so package
   maintainers can keep an old version usable by patching it. `fixes=` also works on
   patches passed to `depends_on(..., patches=...)`.

   You can choose how much deprecation you're willing to tolerate with
   `deprecation:allow` in `packages.yaml`, for all packages or per package:

   ```yaml
   packages:
     all:
       deprecation:
         allow:
         - severity: low
     openssl:
       deprecation:
         allow:
         - severity: none
   ```

   Spack now enforces deprecation the same way for specs built from source and specs
   reused or installed from a build cache. Previously, deprecated binaries could slip
   through. `version(..., deprecated=True)` still works, and it means
   `severity="critical"`. See #52372 and #53134.

5. **Spack is an official Package URL (PURL) type**

   [Package URLs](https://github.com/package-url/purl-spec) are the standard way for
   security tools, vulnerability databases, and SBOM consumers to identify software.
   `spack` is now a registered PURL type
   ([package-url/purl-spec#898](https://github.com/package-url/purl-spec/pull/898)), so
   tools can unambiguously identify packages built by Spack. A Spack PURL contains the
   package repository, the package name, its version, and its DAG hash:

   ```
   pkg:spack/builtin/m4@1.4.21?daghash=4qdsfmgn5hzu4fbg7l5whn3nm5uompg3
   ```

   The SBOMs that Spack generates at install time (new in `v1.2`) now include a PURL for
   each package, so scanners can match Spack-built software against CVE databases. See
   #53193.

6. **Automatic build sandboxing**

   `v1.2` added experimental [Landlock](https://docs.kernel.org/userspace-api/landlock.html)
   sandboxing on Linux. `v1.3` adds an `auto` mode:

   ```yaml
   config:
     sandbox:
       enable: auto
   ```

   With `auto`, Spack sandboxes builds if the kernel supports Landlock, and builds
   without the sandbox (with a note in the build log) if it doesn't. Network blocking
   is applied if the kernel supports it (Linux 6.7+). `enable: true` still fails if the
   sandbox is unavailable, and the default is still `false`. See #53243.

7. **`install: false` specs in environments**

   You can now mark a root spec in an environment with `install: false`:

   ```yaml
   spack:
     specs:
     - mpileaks
     - spec: cmake
       install: false
   ```

   Spack still concretizes the spec together with the rest of the environment, so
   everything else is unified with it, but `spack install` doesn't install it. This
   allows you to turn installation of a spec on or off *without* re-concretizing
   your environment. Roots that depend on an `install: false` spec are also not
   installed. `install:false` specs are not added to the environment's view.
   See #53023.

8. **Module file improvements**

   **Module variants.** Spack can now write a single Tcl module file for several
   installations of the same package version, and you choose an installation by its
   variants when you load it. With this configuration:

   ```yaml
   modules:
     default:
       tcl:
         variants: all
   ```

   two builds of `zlib@1.3.2` that differ only in `+shared` share one module file, and
   you pick one like this:

   ```console
   $ module load -v zlib +shared
   Loading zlib/1.3.2-gcc-13.3.0{build_system=makefile:hash=vzg6net:+optimize:+pic:+shared}
   ```

   If several installations match, Spack loads the one installed first, so installing
   another build doesn't change what `module load zlib` gives you. This requires
   Environment Modules 5.1 or newer with advanced module version specifiers enabled.
   The default is `variants: none`, which leaves module files unchanged (and readable
   by Lmod). See
   [the docs](https://spack.readthedocs.io/en/latest/module_file_support.html#module-variants)
   and #52701.

   **Hierarchical Tcl modules, flat Lmod modules.** The new `hierarchical` option
   controls whether module files are organized in a hierarchy, independent of the module
   system. You can now generate hierarchical Tcl modules (with Environment Modules 5.6+
   or Lmod 8.7.31+), or flat Lmod modules. The defaults are unchanged: Lmod modules are
   hierarchical, and Tcl modules are flat. See
   [the docs](https://spack.readthedocs.io/en/latest/module_file_support.html#hierarchical-modules)
   and #52024.

   Note that Spack no longer has default module roots, so you need to set
   `modules:<set>:roots` to generate module files at all; see the
   [breaking changes](#deprecations-and-potentially-breaking-changes) below.

## Other new features

* **OCI build caches:** `spack buildcache push --env-view` adds an environment view
  layer to OCI images, which keeps `PATH` and friends short in the image (#53361)
* **Concretization cache:** support shared and read-only caches (#52951)
* `spack uninstall -r/--implicit-dependents` uninstalls only the implicitly installed
  dependents of a spec, where `-R/--dependents` uninstalls all of them (#52652)
* `spack audit --skip` skips a single check, and `spack audit list` shows the check IDs
  (#53480)
* `spack mirror add-archive` adds a manually downloaded tarball to a mirror (#52920)
* `autopush`: new `config:autopush:fail_on_error` option (#53349)
* Compilers can define `hipflags:`, and specs can set `hipflags=` (#52826)
* Editor support on Windows (#53154)
* fish: `spacktivate` alias (#52588), and completion of `--scope` names (#53455)

## Deprecations and potentially breaking changes

* Spack no longer writes into `$spack` or `~/.spack` by default. Existing instances
  keep working; see the XDG section above and `spack migrate` (#52468)
* Instances isolated with `spack isolate` in `v1.2` need to be re-isolated: run
  `git checkout etc/spack/include.yaml`, pull, and then run
  `spack isolate --self --reuse-old` (or `--path PATH --reuse-old`) (#53445)
* Spack no longer has default module roots, so it does not generate module files unless
  you configure them. In `v1.2`, the defaults were `$spack/share/spack/modules` (tcl)
  and `$spack/share/spack/lmod` (lmod). To keep generating modules, set
  `modules:<set>:roots`; see
  [the module docs](https://spack.readthedocs.io/en/latest/module_file_support.html)
  (#52468)
* `SPACK_USER_CONFIG_PATH` is now `SPACK_CONFIG_HOME`. The old name still works (#52468)
* `SPACK_USER_CACHE_PATH` now only moves the cache location (`$cache_home`). It no
  longer moves the bootstrap store, package repositories, or stages, which follow
  `$state_home` and `$data_home`. Use `SPACK_STATE_HOME` and `SPACK_DATA_HOME` to move
  those (#52468)
* `compilers.yaml` (deprecated in `v1.0`) is no longer converted automatically, and is
  now an error. Configure compilers as externals in `packages.yaml` instead (#53029)
* `packages:all:compiler` (ignored since `v1.0`) is now an error. To prefer a compiler,
  set `prefer:` on the `c`, `cxx`, and `fortran` virtuals; see
  [the FAQ](https://spack.readthedocs.io/en/latest/frequently_asked_questions.html#code-example-prefer-compiler)
  (#53463)
* Removed options deprecated in `v1.2` (#53461):
  * `spack --profile` and related flags: use `python3 -m cProfile` instead
  * `spack --pdb`: use `python3 -m pdb` instead
  * `spack gpg sign` and `spack gpg verify`: Spack signs and verifies build cache
    entries itself during push and install
  * `spack log-parse --width` and `--jobs`
* Removed `spack info --variants-by-name`, deprecated in `v0.22`. Variants are listed by
  name by default; use `--by-when` for the other order (#53034)
* Removed `spack deprecate --link-type`, deprecated in `v0.23`. It had no effect (#53033)
* Removed `access_pair: [id, secret]` for mirrors, deprecated in `v0.23`. Use
  `access_pair: {id: ..., secret_variable: ...}` (or `id_variable:`), so secrets live
  in environment variables and not in config files (#53031)
* Removed the `frontend`/`backend` (`fe`/`be`) values for `os=` and `target=`, and
  `spack arch -f/-b`, deprecated in `v1.0` (#53008)
* `$padding` in `install_tree:root` is no longer allowed. It was replaced by
  `install_tree:padded_length` in `v0.16` (#19640); see
  [relocation](https://spack.readthedocs.io/en/latest/binary_caches.html#relocation)
  (#53032)
* Mirrors are content-addressed only. The human-readable layout could no longer be
  installed from; use the new `spack mirror add-archive` to add a manually downloaded
  tarball to a mirror (#52920)
* Spack no longer bootstraps `patchelf`. Binaries that would need a longer install
  prefix raise the existing relocation error, and `config:shared_linking:bind` is
  deprecated and has no effect (#53423)
* `version(..., go=...)` no longer works: the Go fetch strategy was broken by changes
  in Go itself, and has been removed (#53460)
* `spack env depfile` is deprecated and will be removed in `v1.4`. The new installer
  builds packages concurrently under its own POSIX jobserver, and joins the jobserver
  of a parent `make`, so `spack -e . install` does what `depfile` + `make -j` did, and
  does it better thanks to native jobserver support. To drive Spack from a `Makefile`,
  call `spack -e . install` from a recipe (#53106)
* `config:installer:old` is deprecated, and the old installer will be removed in `v1.4`
  (#53104)

## Other notable changes

### Performance improvements
* Spec parser is 2x faster (#51836)
* Faster reads of large databases and build cache indexes (#53410)
* solver: don't load clingo on a concretization cache hit (#52953)
* solver: faster setup (#52985), and faster solves with grounding improvements (#52605)
* solver: faster solves with multiple nodes of the same compiler (#53235)
* buildcache: list S3 manifests instead of downloading them (#52684, #53452)
* Faster permission setting after installs (#53072, #53103)

### Concretizer improvements
* solver: enforce constraints requested on direct dependencies (#53446)
* solver: limit propagation of compiler constraints to the link/run closure (#53339)
* solver: allow building on a host with no compilers (#53087)
* solver: prefer providers among roots instead of requiring them (#53183)
* Allow two `bazel`, `nmake`, or `jom` nodes in a DAG (#53400, #52817)

### Improved error messages
* solver: name the cause of a propagated compiler version conflict (#53342)
* solver: show which platform or target can't be targeted (#52996)
* solver: better error when multiple providers compete for a single virtual (#52641)
* Better error from a broken patch hash (#52819)

### Installer
* Builds are terminated and cleaned up on `SIGTERM`, `SIGHUP`, and `^C` (#53217,
  #53344, #53345)
* Build output is forwarded from the start of a build (#53515)
* Externals no longer start a build job (#53477)
* Pipe-based jobserver support, including `--jobserver-fds` for gmake older than 4.2
  (#52814, #53294)
* `--show-log-on-error` shows the full log (#52811)

### Windows
* Access Control List (ACL) based permissions (#51903, #52726)
* Bootstrap clingo on ARM Windows (#52781)
* Better Visual Studio detection (#52784, #52903)

## Notable bugfixes
* Build cache tarballs are extracted with `mtime` 0 (#53428)
* `executable`: don't leak file descriptors to subprocesses (#53293)
* Sourcing a script no longer doubles path variables (#53397)
* buildcache prune: don't delete live blobs (#53351)
* gpg: give the user exclusive access to the gpg home (#52697), and avoid a race when
  creating it (#53525)
* Relocate spliced binaries to external replacements (#53100)

## Package API

This version of Spack supports Package API `v2.8`. The main differences are:

* `v2.8`: `package_api_version` is available from `spack.package`.
* `v2.7`: The `patch()` directive takes a `fixes=` argument.
* `v2.6`: Packages can use the `deprecated()` directive.
* `v2.5`: shipped with Spack `v1.2`.

Note that the `2026.12.0` packages release still uses `v2.2`, so you can use the newest
packages with any Spack back to `v1.0`. We will bump the package repository version
when we start using newer features.

See [the package API](https://spack.readthedocs.io/en/latest/package_api.html) for more.

## Spack community stats

* 476 commits to `spack`, 2,862 commits to `spack-packages`
* 9,215 packages in the 2026.12.0 release, 298 new since 2026.06.0
* 411 people contributed to this release
* 399 committers to packages
* 42 committers to core


# v1.2.3 (2026-12-16)

## Bug fixes

* Environments:
  * Record namespaces of abstract roots when concretizing, so namespaced specs are not re-concretized every time (#52896)
  * `spack env list`: don't descend into directories inside environments (#52933)
  * Fix a stale `concretizer:unify` hint in an error message (#52639)
* Externals:
  * Complete external specs with variant values that the external's version allows (#52988)
  * Cut detected prefixes at the last `bin` or `lib` directory, so an executable in `/home/user/bin/gcc/bin` gets the prefix `/home/user/bin/gcc` rather than `/home/user` (#52282)
* Shell environment and modules:
  * `spack load` adds the `bin` directory to `PATH` only once (#53398)
  * Quote the file and its arguments when sourcing files into an environment (#52829)
  * Allow loading a module that is already loaded (#52752)
  * Suppress output from sourcing the module system's init file (#52740)
* SBOMs:
  * Make `spdxElementId` and checksums compliant with SPDX 2.3 (#53181)
  * Don't call `url_for_version()` for versions resolved from git (#52902)
* Mirrors:
  * Fix expansion of variables in mirror URLs (#53467)
  * Report an unset `access_token_variable` instead of crashing (#53035)
* Fix escaping of config values in solver input, which broke e.g. `-c concretizer:duplicates:max_dupes:cmake:2` (#52898)
* Bootstrap:
  * Verify the sha256 of downloaded binaries (#53232)
  * Install only the clingo binary matching the Python interpreter (#52922)
* `spack audit`: fail when a configured repository cannot be constructed, instead of auditing nothing and passing (#53099)
* `spack buildcache push`: show key fingerprints when several signing keys are available (#52884)
* `spack log-parse`: fix reading a log from stdin (#52809)
* Fix loading extension commands whose names end in `p` or `y` (#53483)
* Reject empty version ranges such as `2:1` and `1.21:1.20` (#53201)
* `spack test run`: find specs installed in upstream databases (#53204)
* `spack clean --python-cache`: skip symlinked `__pycache__` directories, so environment views are left alone (#53258)

## Enhancements

* `spack audit`: add `--skip` to skip a single check; `spack audit list` shows the check IDs (#53480)
* Update vendored archspec to v0.2.9, which adds Intel Alder Lake and Arrow Lake, AMD Zen 6, Neoverse V3 and Apple M5, among others (#52855, #52919, #53261, #53402, #53433)


# v1.2.2 (2026-07-20)

## Bug fixes

* Concretization cache:
  * Fix accidental exponential complexity issue in spec hash, and disable for spliced specs (#52665)
  * Fix serialization issues with abstract input spec (#52714, #52716)
  * Prune cache only after write (#52715)
  * Reduce excessive syscalls (#52721)
* Make ``spack --disable-locks`` apply to all file system locks used by Spack (#52270)
* Fix a patch file lookup issue when using multiple package repositories (#52675)
* Fix a few issues with ``spack isolate --self`` (#52725)
* Fix an issue where repositories did not raise InvalidNamespaceError correctly (#52689)


# v1.2.1 (2026-07-06)

## Bug fixes

* Installer bugfixes:
  * Fix a hang of the new installer when running under forkserver (#52621)
  * Sanitize the computed build log filename (#52660)
  * Allow local installs for packages missing in upstream (#52630)
  * Restore `working_dir` in build subprocess (#52576)
* Solver bugfixes:
  * Restore performance on macOS (#52604, #52603)
  * Fix the solver heuristic for `build_set_id` (#52634)
  * Drop noisy debug message (#52640)
* Fix environment view regeneration when using multiple overlayfs layers (#52594)
* Fix `spack cd -e` and other dash-prefixed args in fish (#52586)
* Fix `spack location` with `-v` / `--view` and no environment active (#52587)
* Allow multiple `py-setuptools-scm` specs in a dependency graph (#52595)
* Fix overly strict file permission issue when updating config files (#52653)
* Fix `libc` detection when `-Wl,--dynamic-linker` is passed with two dashes (#52626)
* Fix config warning messages when there's no associated source file (#52638)
* Handle empty list of URLs when generating BOM (#52585)
* Fix temporary dir logic sometimes hitting a Windows code path on POSIX platforms (#52600)


# v1.2.0 (2026-06-21)

`v1.2.0` is a major feature release. The main changes you'll notice are the **new,
parallel installer** and the **many performance improvements** we've added. There are
also usability features like **concretization groups**, and security features like
**experimental build sandboxing** and **SBOM generation**.

## Major new features

1. **New installer**

   Spack `v1.2.0` defaults to the new installer, which is a completely rewritten package
   installer designed for better performance and improved user experience. This was an
   experimental feature in `v1.1.0`. The new installer takes advantage of much more
   build parallelism by scheduling multiple package builds concurrently and sharing
   their work dynamically using a jobserver.

   The most visible change is the new interactive Terminal User Interface (TUI). It
   shows an overview of all active, concurrently running builds, and lets you follow
   logs of specific builds by pressing `v`, `n` (next), or `p` (previous).

   The new installer is a single-threaded, event-driven build scheduler using
   non-blocking I/O. A single `spack install` process exploits DAG-level parallelism by
   scheduling independent package builds concurrently. All concurrent builds share a
   jobserver (a POSIX pipe) set up by Spack to manage composable parallelism, which
   allows builds to dynamically share work up to a job limit. For example, while one
   package is restricted to a single-threaded configure step, other, more parallel
   builds can claim the idle jobs. The new installer also optimizes database writes,
   which is noticeable when installing many packages from a binary cache.

   See [the docs](https://spack.readthedocs.io/en/latest/installing.html) and this
   [talk from HPSFCon2026](https://youtu.be/zJ3S9CFJ5ZM?si=UdsPTlGOJ9YxPyZP) for more
   details.

2. **Concretization Groups**

   A single environment can now have named groups of specs with their own local
   concretization preferences and dependencies. You can use this to control
   concretization order, e.g. if you need to bootstrap a compiler to build certain
   applications:

   ```yaml
   spack:
     specs:
     - group: compiler
       specs:
       - gcc@15.2

     - group: apps
       needs: [compiler]
       specs:
       - hdf5 %gcc@15.2
       - libtree %gcc@15.2
   ```

   Or, you can use it to provide different targets, variants, or other preferences for
   specific groups:

   ```yaml
   spack:
     specs:
     - group: apps-x86_64_v3
       specs:
       - gromacs
       - quantum-espresso
       override:
         packages:
           all:
             prefer:
             - target=x86_64_v3

     - group: apps-x86_64_v4
       specs:
       - gromacs
       - quantum-espresso
       override:
         packages:
           all:
             prefer:
             - target=x86_64_v4
   ```

   Each group is concretized independently, and concrete specs from dependency groups
   are included in each group's solve. Previously, workflows like these required multiple
   environments. See the
   [environment docs](https://spack.readthedocs.io/en/latest/environments.html#spec-groups)
   and #51891, #52244, #52489 for more information.

3. **Concretization Caching**

   You should notice a significant speedup when running the same concretization multiple
   times. Spack now caches concretization results and can detect when a solve will be
   the same. For example, if you run:

   ```console
   spack spec hdf5
   spack install hdf5
   ```

   Spack now only has to concretize `hdf5` one time. Concretization caching was
   introduced as an experimental feature in `v1.1.0`, and it is now enabled by default.

4. **Generate SBOMs during package installation**

   Software Bills of Materials (SBOMs) are standardized files that list the components,
   dependencies, and licenses included in an installation. They are gaining traction in
   the security world, as they can be consumed and analyzed by tools to detect CVEs and
   other software compliance issues.

   Spack now automatically generates SPDX 2.3 SBOMs at install time. The files can be
   found in the `$prefix/.spack/sbom` directory, where `$prefix` is a package's
   installation prefix. Spack SBOMs currently contain the NTIA Minimum Elements
   (supplier, component name, version, unique identifiers, and dependency relationships)
   where the information is available from Spack metadata.

   More in
   [the docs](https://spack.readthedocs.io/en/latest/advanced_topics.html#software-bill-of-materials-sbom)
   and #51760.

5. **New command:** `spack isolate`

   `spack isolate` provides a mechanism for isolating a single Spack instance from
   `~/.spack`. It modifies the current Spack instance by setting the `user`
   configuration scope to use a custom path, and it uses an `isolate` configuration
   scope to move caches and stages that usually default to `~/.spack` to the custom
   location, as well.

   There are three ways to use it:
   1. `spack isolate --self` will modify Spack to only write to its own prefix (i.e.,
      the `$spack` directory);
   2. `spack isolate --path PATH` will modify Spack to only write to a custom `PATH` of
      your choosing; and
   3. `spack isolate --undo` will revert Spack's internal config and undo the isolation.

   See
   [the documentation](https://spack.readthedocs.io/en/latest/configuration.html#spack-isolate)
   for more.


## Experimental sandboxing

Spack v1.2 adds experimental support for
[Linux Landlock](https://docs.kernel.org/userspace-api/landlock.html) as a sandbox.
Linux Landlock is a relatively new kernel feature (5.13+) that allows a process to
self-restrict its file system read/write/execute permissions further. It is a very
lightweight syscall that does not require root privileges or support for unprivileged
namespaces (as is typical for container runtimes).

Landlock is a good fit for Spack, as it allows us to deny write access to all
directories except the build stage and install prefix, while giving read/execute
permissions only to the build stage and dependency prefixes. Users can specify further
executables, libraries, and directories to be readable, writeable or executable. Looking
forward (Spack v1.3), we aim to make the sandbox default to enable fully reproducible,
isolated, unprivileged builds.

See #52334 for more details.

## Deprecations and potentially breaking changes
* GPG commands would previously silently trust keys by default. They now require a `--yes-to-all`
  argument, and by default they will interactively prompt for trust (#52430)
* deprecate `spack gpg verify` and `spack gpg sign` as unnecessary (#52431)
* spack install: deprecate `--dont-restage` (#51604)
* `main.py`: deprecate --pdb, drop SIGINT handler (#52281)
* `main.py`: deprecate --profile flags (#52301)
* `spack compiler`: remove deprecated `--mixed-toolchain` option (#51726)
* `include_concrete:` is now deprecated in favor of `include: [spack.lock]` (#51900)

## Other notable changes

### Core development
* `spack style` now uses `ruff` instead of `flake8`, `isort`, and `black` (#52156)
* we now provide python 3.14 binaries for bootstrapping (#51580)

### Improved error messages
* solver: error out early for non-existing and deprecated versions (#51555)
* solver: improve version constraint error messages (#51926)
* solver: remove internal errors in the solver (#51642)

### Performance improvements
* views: collapse unique subtrees in symlink case (#52135)
* solver: simplify encoding of versions (#51591)
* solver: manually optimize trigger_node projections (#51605)
* solver: optimize the encoding of the model (#51612)
* solver: reduce grounding size of satisfied/2 facts (#51625)
* solver: avoid repeated external "parsing" (#51653)
* solver: improve the number of cache hits for triggers and effects (#51863)
* solver: improve version encoding (#51872)
* solver: simplify and improve encoding of variants (#51988)
* `asp.py`: do not sort pkg.dependencies and versions (#51632)
* `asp.py`: move Spec.__str__ out of loop (#51629)
* `Spec.format`: speed up common case (#51630)
* Avoid expensive module level code (#51650)
* Git Fetch: Optimize clone for single commits (#51577)
* `ctest_log_parser.py`: faster and sequential (#52249)
* `setup-env.sh`: speed up when no module command (#52245)

### Concretizer improvements
* solver now supports clingo v6 (#52411)
* solver: prefer best compiler above one with no penalty on variants (take 2) (#52109)
* solver: match glibc constraints by hash (#51559)
* solver: exclude externals from deprecation penalties (#51764)
* solver: deterministic concretization with non-default variant values (#51780)
* solver: fix variant penalty for variants defined with a validator function (#51844)
* solver: account for variant penalties correctly when only one of multiple values is "set" (#51847)
* solver: requiring at least a subset of default values of a multivalued variant should not influence concretization (#51851)
* solver: don't give a penalty for compiler reuse on compilers (#51744)

### UI and commands
* Include/exclude specs from binary caches (mirrors) (#52371)
* `spack config`: add `--group` option (#52025)
* add command `spack location --view` (#52177)
* log parser: `tail -n` like support (#52279)
* `spack repo remove`: allow removing from unspecified scope (#51563)
* Add `--profile-file filename` option to save cProfile stats. (#51543)
* spack repo: add show-version-updates command (#52170)
* spack repo list: machine readable output with --json (#51950)
* Allow env variables in package_attributes (#52450)
* Show `[b]` in `spack concretize` and other commands when a package is not installed
  but is available from a binary cache (#52493)

## Notable bugfixes
* bugfix: don't stop early when other spack process is installing (#51539)
* macos: allow installing binaries from older os (#52390)
* solver: disable compiler mixing per-language (#51796)
* solver: fix rule for virtuals that are provided together (#52021)
* solver: fix bugs with multiple intel-oneapi-compilers versions (#52441)
* solver: fix issue with conditional language dependencies (#51692)

## Package API

This version of Spack supports Package API `v2.5`. The main differences are:

* `v2.5`: Packages can use `hip-lang` and `cuda-lang` virtuals.
* `v2.4`: Packages can contain specs with `%%` (though we don't advise it).
* `v2.3`: `version()` supports a `git_sparse_paths` argument.
* `v2.2`: shipped with Spack `v1.0`.

Note that the `2026.06.0` packages release still uses `v2.2`, which is compatible with
Spack `v1.0`. We will bump the package repository version when we start using newer
features.

See [the package API](https://spack.readthedocs.io/en/latest/package_api.html) for more.

## Spack community stats

* 592 commits to `spack`, 2,426 commits to `spack-packages`
* 8,611 packages in the 2026.06.0 release, 302 new since 2025.11.0
* 362 people contributed to this release
* 354 committers to packages
* 37 committers to core

See the [2026.06.0 release](https://github.com/spack/spack-packages/releases/tag/v2026.06.0) of [spack-packages](https://github.com/spack/spack-packages/) for more details.


# v1.1.1 (2026-01-14)

## Usability and performance enhancements

* solver: do a precheck for non-existing and deprecated versions #51555
* improvements to solver performance (PRs 51591, 51605, 51612, 51625)
* python 3.14 support (PRs 51686, 51687, 51688, 51689, 51663)
* display when conditions with dependencies in spack info #51588
* spack repo remove: allow removing from unspecified scope #51563
* spack compiler info: show non-external compilers too #51718

## Improvements to the experimental new installer

* support forkserver #51788 (for python 3.14 support)
* support --dirty, --keep-stage, and `skip patch` arguments #51558
* implement --use-buildcache, --cache-only, --use-cache and --only arguments #51593
* implement overwrite, keep_prefix #51622
* implement --dont-restage #51623
* fix logging #51787

## Bugfixes

* repo.py: support rhel 7 #51617
* solver: match glibc constraints by hash #51559
* buildache list: list the component prefix not the root #51635
* solver: fix issue with conditional language dependencies #51692
* repo.py: fix checking out commits #51695
* spec parser: ensure toolchains are expanded to different objects #51731
* RHEL7 git 1.8.3.1 fix #51779
* RewireTask.complete: return value from \_process\_binary\_cache\_tarball #51825

## Documentation

* docs: fix default projections setting discrepancy #51640


# v1.1.0 (2025-11-14)

`v1.1.0` features major improvements to **compiler handling** and **configuration management**, a significant refactoring of **externals**, and exciting new **experimental features** like a console UI for parallel installations and concretization caching.

## Major new features

1. **Enhanced Compiler Control and Unmixing**

   * Compiler unmixing (#51135)
   * Propagated compiler preferences (#51383)

   In Spack v1.0, support for compilers as nodes made it much easier to mix compilers for the same language on different packages in a Spec. This increased flexibility, but did not offer  options to constrain compiler selection when needed.

   * #51135 introduces the `concretizer:compiler_mixing` config option. When disabled, all specs in the "root unification set" (root specs and their transitive link/run deps) will be assigned a single compiler for each language. You can also specify a list of packages to be excepted from the restriction.

   * #51383 introduces the `%%` sigil in the spec syntax. While `%` specifies a direct dependency for a single node, `%%` specifies a dependency for that node and a preference for its transitive link/run dependencies (at the same priority as the `prefer` key in `packages.yaml` config).

2. **Customizable configuration** (#51162)

   All configuration now stems from `$spack/etc/spack` and `$spack/etc/spack/defaults`, so the owner of a spack instance can have full control over what configuration scopes exist.

   * Scopes included in configuration can be named, and the builtin `site`, `user`, `system`, etc. scopes are now defined in configuration rather than hard-coded.
   * `$spack/etc/spack/defaults` is the lowest priority.
   * `$spack/etc/spack` *includes* the other scopes at lower precedence than itself.
   * You can override with any scopes *except* the defaults with `include::`. e.g., `include::[]` in an environment allows you to ignore everything but defaults entirely.

   Here is `$spack/etc/spack/include.yaml`:

   ```yaml
   include:
     # user configuration scope
     - name: "user"
       path: "~/.spack"
       optional: true
       when: '"SPACK_DISABLE_LOCAL_CONFIG" not in env'

     # site configuration scope
     - name: "site"
       path: "$spack/etc/spack/site"
       optional: true

     # system configuration scope
     - name: "system"
       path: "/etc/spack"
       optional: true
       when: '"SPACK_DISABLE_LOCAL_CONFIG" not in env'
   ```

   NOTE: This change inverts the priority order of configuration in `$spack/etc/spack` and `~/.spack`.

   See the [configuration docs](https://spack.readthedocs.io/en/latest/configuration.html) and
   [include docs](https://spack.readthedocs.io/en/latest/include_yaml.html) for
   more information.

3. **Git includes** (#51191)

   Configuration files can now be included directly from a **remote Git repository**. This allows for easier sharing and versioning of complex configurations across teams or projects. These entries accept the same syntax as remote repository configuration, and can likewise be conditional with `when:`.

   ```yaml
   include:
   - git: https://github.com/spack/spack-configs
     branch: main
     when: os == "centos7"
     paths:
     - USC/config/config.yaml
     - USC/config/packages.yaml
   ```

   See [the docs](https://spack.readthedocs.io/en/latest/include_yaml.html#git-repository-files) for details.

4. **Externals Can Now Have Dependencies** (#51118)

   Externals are treated as concrete specs, so there is a 1:1 mapping between an entry in `packages.yaml` and any installed external spec (for a fixed repository).

   Their YAML specification has been extended to allow modeling dependencies of external specs. This might be quite useful to better capture e.g. ROCm installations that are already installed on a given system, or in similar cases.

   To be backward compatible with external specs specifying a compiler, for instance `mpich %gcc@9`, Spack will match the compiler specification to an existing external. It will fail when the specification is ambiguous, or if it does not match any other externals.


## Experimental Features

5. **New installer UI** (experimental, see #51434)

   New, experimental console UI for the Spack installer that allows:

   * Spack to show progress on multiple parallel processes concurrently;
   * Users to view logs for different installations independently; and
   * Spack to share a jobserver among multiple parallel builds.

   Demo: https://asciinema.org/a/755827

   Usage:

   * Run this to enable by default (and persist across runs):
     ```
     spack config add config:installer:new
     ```
     or use:
     ```
     spack -c config:installer:new install ...
     ```
     to try one run with the new UI.
   * The `-j` flag in spack install `-j <N> ...` is all you need, it will build packages in parallel. There is no need to set `-p`; the installer spawns as many builds as it can and shares work by default.
   * Use `n` for next logs and `p/N` for previous logs
   * Use `v` to toggle between logs and overview
   * Use `q` or `Esc` to go from logs back to overview.
   * Use `/` to enter search mode: filters the overview as you type; press `Enter` to follow logs or `Esc` to exit search mode.

   > [!WARNING]
   > This feature is experimental because it is not feature-complete to match the existing installer. See the issue #51515 for a list of features that are not completed. Particularly note that the new installer locks the entire database, and other spack instances will not install concurrently while it is running.

6. **Concretization Caching** (experimental, see #50905, #51448)

   Spack can cache concretization outputs for performance. With caching, Spack will still set up the concretization problem, but it can look up the solve result and avoid long solve times. This feature is currently off by default, but you can enable it with:

   ```
   spack config add concretizer:concretization_cache:enable:true
   ```

   > [!WARNING]
   > Currently there is a bug that the cache will return results that do not properly reflect changes in the `package_hash` (that is, changes in the `package.py` source code). We will enable caching by default in a future release, when this bug is fixed.

## Potentially breaking changes
* Configurable configuration changes the precedence of the `site` scope.
    * The `spack` scope (in `/etc/spack` within the Spack installation) is now the highest precedence scope
    * The `site` scope is now *lower* precedence than `spack` and `user`.
    * If you previously had configuration files in in `$spack/etc/spack`, they will take precedence over configuration in `~/.spack`. If you do not want that, move them to `$spack/etc/spack/site`.
    * See #51162 for details.
* Fixed a bug with command-line and environment scope ordering. The environment scope could previously override custom command-line scopes. Now, the active environment is *always* lower precedence than any configuration scopes provided on the command line. (#51461)

## Other notable improvements

### Improved error messages
* solver: catch invalid dependencies during concretization (#51176)
* improved errors for requirements (#45800)

### Performance Improvements
* `spack mirror create --all` now runs in parallel (#50901)
* `spack develop`: fast automatic reconcretization (#51140)
* Don't spawn a process for `--fake` installs (#51491)
* Use `gethostname` instead of `getfqdn` (#51481)
* Check for `commit` variant only if not developing (#51507)
* Concretization performance improvements (#51160, #51152, #51416)
* spack diff: fix performance bug (#51270)

### Concretizer improvements
* concretizer: fix direct dep w/ virtuals issue (#51037)
* solver: reduce items in edge optimizations (#51503)

### UI and Commands
* Managed environments can now be organized into folders (#50994)
* `spack info` shows full info about conditional dependencies and can filter by spec. (#51137)
* `spack help` is now reorganized and has color sections (#51484)
* `spack clean --all` means all (no exception for bootstrap cache) (#50984)
* `--variants-by-name` no longer used (#51450)
* `spack env create`: allow creation from env or env dir (#51433)

## Notable bugfixes
* mirror: clean up stage when retrying (#43519)
* Many smaller concretization fixes (#51361, #51355, #51341, #51347, #51282, #51190, #51226, #51065, #51064, #51074)
* Bugfix for failed multi-node parallel installations (#50933)

## Spack community stats

* 1,681 commits
* 8,611 packages in the 2025.11.0 release, 112 new since 2025.07.0
* 276 people contributed to this release
* 265 committers to packages
* 31 committers to core

See the [2025.11.0 release](https://github.com/spack/spack-packages/releases/tag/v2025.11.0) of [spack-packages](https://github.com/spack/spack-packages/) for more details.


# v1.0.4 (2026-02-23)

## Bug fixes

* Concretizer bugfixes:
  * solver: remove a special case for provider weighting #51347
  * solver: improve timeout handling and add Ctrl-C interrupt safety #51341
  * solver: simplify interrupt/timeout logic #51349
* Repo management bugfixes:
  * repo.py: support rhel 7 #51617
  * repo.py: fix checking out commits #51695
  * git: pull_checkout_branch RHEL7 git 1.8.3.1 fix #51779
  * git: fix locking issue in pull_checkout_branch #51854
  * spack repo remove: allow removing from unspecified scope #51563
* build_environment.py: Prevent deadlock on install process join #51429
* Fix typo in untrack_env #51554
* audit.py: fix re.sub(..., N) positional count arg #51735

## Enhancements

* Support Macos Tahoe (#51373, #51394, #51479)
* Support for Python 3.14, except for t-strings (#51686, #51687, #51688, #51697, #51663)
* spack info: show conditional dependencies and licenses; allow filtering #51137
* Spack fetch less likely to fail due to AI download protections #51496
* config: relax concurrent_packages to minimum 0 #51840
  * This avoids forward-incompatibility with Spack v1.2
* Documentation improvements (#51315, #51640)


# v1.0.3 (2026-02-20)

Skipped due to a failure in the release process.


# v1.0.2 (2025-09-11)

## Bug Fixes

* `spack config edit` can now open malformed YAML files. (#51088)
* `spack edit -b` supports specifying the repository path or its namespace. (#51084)
* `spack repo list` escapes the color code for paths that contain `@g`. (#51178)
* Fixed various issues on the solver:
  * Improved the error message when an invalid dependency is specified in the input. (#51176)
  * Build the preferred compiler with itself by default. (#51201)
  * Fixed a performance regression when using `unify:when_possible`. (#51226)
  * Fixed an issue with strong preferences, when provider details are given. (#51263)
  * Fixed an issue when specifying flags on a package that appears multiple times in the DAG. (#51218)
* Fixed a regression for `zsh` in `spack env activate --prompt`. (#51258)
* Fix a few cases where the `when` context manager was not dealing with direct dependencies correctly. (#51259)
* Various fixes to string representations of specs. (#51207)

## Enhancements

* Various improvements to the documentation (#51145, #51151, #51147, #51181, #51172, #51188, #51195)
* Greatly improve the performance of `spack diff`. (#51270)
* `spack solve` highlights optimization weights in a more intuitive way. (#51198)

# v1.0.1 (2025-08-11)

## Bug Fixes

* Ensure forward compatibility of package hashing with the upcoming Python 3.14 release. (#51042)
* The `spack diff` command now shows differences in runtime dependencies (e.g., `gcc-runtime`, `glibc`), which were previously hidden. (#51076)
* Fix a regression where the solver would mishandle a compiler that was required as both a build and a link dependency. (#51074)
* Resolved issues with selecting external packages that have a specific compiler specified. (#51064)
* Fix a bug where the concretizer would compute solution scores incorrectly when the package does not depend on a compiler. (#51037)
* The solver now correctly evaluates and respects package requirements that specify a hash. (#51065)
* Fix an issue where sparse checkouts for different packages could overwrite each other in a source cache or mirror. (#51080)
* Prevent `spack repo add` from overwriting the default branch when initially cloning a repository. (#51105)
* Add exception handling for bad URLs when fetching git provenance information. (#51022)
* Spack no longer conflates git warning messages with command output. (#51045)
* Fix an issue with non-path-based package repositories in environments. (#51055)
* Spack now validates the terminal size and will fall back to `LINES` and `COLUMNS` environment variables if detection fails. (#51090)
* Fix an issue where the package's fetcher was not being set correctly. (#51108)
* Ensure `spack tutorial` clones Spack v1.0 instead of v0.23. (#51091)

## Enhancements

* Various improvements to the documentation (#51014, #51033, #51039, #51049, #51066, #51073, #51079, #51082, #51083, #51086, #51126, #51131, #51132, #51025)


# v1.0.0 (2025-07-20)

`v1.0.0` is a major feature release and a significant milestone. It introduces compiler
dependencies, a foundational change that has been in development for almost seven years,
and the project's first stable package API.

If you are interested in more information, you can find more details on the road to
v1.0, as well as its features, in talks from the 2025 Spack User Meeting. For example:
* [State of the Spack Community](https://www.youtube.com/watch?v=4rInmUfuiZQ&list=PLRKq_yxxHw29-JcpG2CZ-xKK2U8Hw8O1t&index=2)
* [Spack v1.0 overview](https://www.youtube.com/watch?v=nFksqSDNwQA&list=PLRKq_yxxHw29-JcpG2CZ-xKK2U8Hw8O1t&index=4)

Introducing some of these features required us to make breaking changes. In most cases,
we've also provided tools (in the form of Spack commands) that you can use to
automatically migrate your packages and configuration.

## Overview

- [Overview](#overview)
- [Stable Package API](#stable-package-api)
    - [Separate Package Repository](#separate-package-repository)
    - [Updating and Pinning Packages](#updating-and-pinning-packages)
    - [Breaking changes related to package repositories](#breaking-changes-related-to-package-repositories)
    - [Migrating to the new package API](#migrating-to-the-new-package-api)
- [Compiler dependencies](#compiler-dependencies)
    - [Compiler configuration](#compiler-configuration)
    - [Languages are virtual dependencies](#languages-are-virtual-dependencies)
    - [The meaning of % has changed](#the-meaning-of-%25-has-changed)
    - [Virtual assignment syntax](#virtual-assignment-syntax)
    - [Toolchains](#toolchains)
    - [Ordering of variants and compilers now matters](#ordering-of-variants-and-compilers-now-matters)
- [Additional Major Features](#additional-major-features)
    - [Concurrent Package Builds](#concurrent-package-builds)
    - [Content-addressed build caches](#content-addressed-build-caches)
    - [Better provenance and mirroring for git](#better-provenance-and-mirroring-for-git)
    - [Environment variables in environments](#environment-variables-in-environments)
    - [Better include functionality](#better-include-functionality)
- [New commands and options](#new-commands-and-options)
- [Notable refactors](#notable-refactors)
- [Documentation](#documentation)
- [Notable Bugfixes](#notable-bugfixes)
- [Additional deprecations, removals, and breaking changes](#additional-deprecations-removals-and-breaking-changes)
- [Spack community stats](#spack-community-stats)

## Stable Package API

In Spack `v1.0`, the package repository is separate from the Spack tool, giving you more
control over the versioning of package recipes. There is also a stable
[Package API](https://spack.readthedocs.io/en/latest/package_api.html) that is versioned
separately from Spack.

This release of Spack supports package API from `v1.0` up to `v2.2`. The older `v1.0`
package API is deprecated and may be removed in a future release, but we are
guaranteeing that any Spack `v1.x` release will be backward compatible with Package API
`v.2.x` -- i.e., it can execute code from the packages in *this* Spack release.

See the
[Package API Documentation](https://spack.readthedocs.io/en/latest/package_api.html) for
full details on package versioning and compatibility. The high level details are:

  1. The `spack.package` Python module defines the Package API;
  2. The Package API *minor version* is incremented when new functions or classes are exported from `spack.package`; and
  3. The major version is incremented when functions or classes are removed or have breaking changes to their signatures (a rare occurrence).

This independent versioning allows package authors to utilize new Spack features without
waiting for a new Spack release. Older Spack packages (API `v1.0`) may import code from
outside of `spack.package`, e.g., from `spack.*` or `llnl.util.*`. This is deprecated
and *not* included in the API guarantee. We will remove support for these packages in a
future Spack release.

### Separate Package Repository

The Spack `builtin` package repository no longer lives in the Spack git repository. You
can find it here:

* https://github.com/spack/spack-packages

Spack clones the package repository automatically when you first run, so you do not have
to manage this manually. By default, Spack version `v1.0` uses the `v2025.07` release of
`spack-packages`. You can find out more about it by looking at the
[package releases](https://github.com/spack/spack-packages/releases).

Downloaded package repos are stored by default within `~/.spack`, but the fetch
destination can be configured. (#50650). If you want your package repository to live
somewhere else, run, e.g.:

```
spack repo set --destination ~/spack-packages builtin
```

You can also configure your *own* package repositories to be fetched automatically from
git urls, just as you can with `builtin`. See the
[repository configuration docs](https://spack.readthedocs.io/en/latest/repositories.html)
for details.

### Updating and Pinning Packages

You can tell Spack to update the core package repository from a branch. For example, on
`develop` or on a release, you can run commands like:

  ```shell
  # pull the latest packages
  spack repo update
  ```
or

  ```shell
  # check out a specific commit of the spack-packages repo
  spack repo update --commit 2bf4ab9585c8d483cc8581d65912703d3f020393 builtin
  ```

which will set up your configuration like this:

  ```yaml
  repos:
    builtin:
      git: "https://github.com/spack/spack-packages.git"
      commit: 2bf4ab9585c8d483cc8581d65912703d3f020393
  ```

You can use this within an environment to pin a specific version of its package files.
See the
[repository configuration docs](https://spack.readthedocs.io/en/latest/repositories.html)
for more details (#50868, #50997, #51021).

### Breaking changes related to package repositories

1. The builtin repo now lives in `var/spack/repos/spack_repo/builtin` instead of
   `var/spack/repos/builtin`, and it has a new layout, which you can learn about in the
   [repo docs](https://spack.readthedocs.io/en/latest/repositories.html).

2. The module `spack.package` no longer exports the following symbols, mostly related to
   build systems: `AspellDictPackage`, `AutotoolsPackage`, `BundlePackage`,
   `CachedCMakePackage`, `cmake_cache_filepath`, `cmake_cache_option`,
   `cmake_cache_path`, `cmake_cache_string`, `CargoPackage`, `CMakePackage`,
   `generator`, `CompilerPackage`, `CudaPackage`, `Package`, `GNUMirrorPackage`,
   `GoPackage`, `IntelPackage`, `IntelOneApiLibraryPackageWithSdk`,
   `IntelOneApiLibraryPackage`, `IntelOneApiStaticLibraryList`, `IntelOneApiPackage`,
   `INTEL_MATH_LIBRARIES`, `LuaPackage`, `MakefilePackage`, `MavenPackage`,
   `MesonPackage`, `MSBuildPackage`, `NMakePackage`, `OctavePackage`, `PerlPackage`,
   `PythonExtension`, `PythonPackage`, `QMakePackage`, `RacketPackage`, `RPackage`,
   `ROCmPackage`, `RubyPackage`, `SConsPackage`, `SIPPackage`, `SourceforgePackage`,
   `SourcewarePackage`, `WafPackage`, `XorgPackage`

   These are now part of the `builtin` package repository, not part of core spack or its
   package API. When using repositories with package API `v2.0` and higher, *you must
   explicitly import these package classes* from the appropriate module in
   `spack_repo.builtin.build_systems` (see #50452 for more).

   e.g., for `CMakePackage`, you would write:

     ```python
     from spack_repo.builtin.build_systems.cmake import CMakePackage
     ```

   Note that `GenericBuilder` and `Package` *are* part of the core package API. They are
   currently re-exported from `spack_repo.builtin.build_systems.generic` for backward
   compatibility but may be removed from the package repo. You should prefer to import
   them from `spack.package`.

   The original names will still work for old-style (`v1.0`) package repositories but
   *not* in `v2.0` package repositories. Note that this means that the API stability
   promise does *not* include old-style package repositories. They are deprecated and
   will be removed in a future version. So, you should update as soon as you can.

3. Package directory names within `v2.0` repositories are now valid Python modules

    | Old                   | New                   | Description                         |
    |-----------------------|-----------------------|-------------------------------------|
    | `py-numpy/package.py` | `py_numpy/package.py` | hyphen is replaced by underscore.   |
    | `7zip/package.py`     | `_7zip/package.py`    | leading digits now preceded by _    |
    | `pass/package.py`     | `_pass/package.py`    | Python reserved words preceded by _ |


4. Spack has historically injected `import` statements into package recipes, so there
   was no need to use `from spack.package import *` (though we have included it in
   `builtin` packages for years. `from spack.package import *` (or more specific
   imports) will be necessary in packages. The magic we added in the early days of Spack
   was causing IDEs, code editors, and other tools not to be able to understand Spack
   packages. Now they use standard Python import semantics and should be compatible with
   modern Python tooling. This change was also necessary to support Python 3.13. (see
   #47947 for more details).

### Migrating to the new package API

Support will remain in place for the old repository layout for *at least a year*, so
that you can continue to use old-style repos in conjunction with earlier versions. If
you have custom repositories that need to migrate to the new layout, you can upgrade
them to package API `v2.x` by running:

```
spack repo migrate
```

This will make the following changes to your repository:

   1. If you used to import from `spack.pkg.builtin` in Python, you now need to import
      from `spack_repo.builtin` instead:

       ```python
       # OLD: no longer supported
       from spack.pkg.builtin.my_pkg import MyPackage

       # NEW: spack_repo is a Python namespace package
       from spack_repo.builtin.packages.my_pkg.package import MyPackage
       ```
   2. Normalized directory names for packages
   3. New-style `spack.package` imports

See #50507, #50579, and #50594 for more.

## Compiler dependencies

Prior to `v1.0`, compilers in Spack were attributes on nodes in the spec graph, with a
name and a version (e.g., `gcc@12.0.0`). In `v1.0` compilers are packages like any other
package in Spack (see #45189). This means that they can have variants, targets, and
other attributes that regular nodes have.

Here, we list the major changes that users should be aware of for this new model.

### Compiler configuration

In Spack `v1.0`, `compilers.yaml` is deprecated. `compilers.yaml` is still read by
Spack, if present. We will continue to support this for at least a year, but we may
remove it after that. Users are encouraged to migrate their configuration to use
`packages.yaml` instead.

Old style `compilers.yaml` specification:

```yaml
compilers:
  - compiler:
      spec: gcc@12.3.1
      paths:
         c: /usr/bin/gcc
         cxx: /usr/bin/g++
         fc: /usr/bin/gfortran
       modules: [...]
```

New style `packages.yaml` compiler specification:

```yaml
packages:
  gcc:
    externals:
    - spec: gcc@12.3.1+binutils
      prefix: /usr
      extra_attributes:
        compilers:
          c: /usr/bin/gcc
          cxx: /usr/bin/g++
          fc: /usr/bin/gfortran
        modules: [...]
```

See
[Configuring Compilers](https://spack.readthedocs.io/en/latest/configuring_compilers.html)
for more details.


### Languages are virtual dependencies

Packages that need a C, C++, or Fortran compiler now **must** depend on `c`, `cxx`, or
`fortran` as a build dependency, e.g.:

```python
class MyPackage(Package):
    depends_on("c", type="build")
    depends_on("cxx", type="build")
    depends_on("fortran", type="build")
```

Historically, Spack assumed that *every* package was compiled with C, C++, and Fortran.
In Spack `v1.0`, we allow packages to simply not have a compiler if they do not need
one. For example, pure Python packages would not depend on any of these, and you should
not add these dependencies to packages that do not need them.

[Spack `v0.23`](https://github.com/spack/spack/releases/tag/v0.23.0) introduced language
virtual dependencies, and we have back-ported them to `0.21.3` and `v0.22.2`. In pre-1.0
Spack releases, these are a no-op. They are present so that language dependencies do not
cause an error. This allows you to more easily use older Spack versions together with
`v1.0`.

See #45217 for more details.

### The meaning of `%` has changed

In Spack `v0.x`, `%` specified a compiler with a name and an optional version. In Spack
`v1.0`, it simply means "direct dependency". It is similar to the caret `^`, which means
"direct *or* transitive dependency".

Unlike `^`, which specifies a dependency that needs to be unified for the whole graph,
`%` can specify direct dependencies of particular nodes. This means you can use it to
mix and match compilers, or `cmake` versions, or any other package for which *multiple*
versions of the same build dependency are needed in the same graph. For example, in this
spec:

```
foo ^hdf5 %cmake@3.1.2 ^zlib-ng %cmake@3.2.4
```

`hdf5` and `zlib-ng` are both transitive dependencies of `foo`, but `hdf5` will be built
with `cmake@3.1.2` and `zlib-ng` will be built with `%cmake@3.2.4`. This is similar to
mixing compilers, but you can now use `%` with other types of build dependencies, as
well. You can have multiple versions of packages in the same graph, as long as they are
purely build dependencies.

### Virtual assignment syntax

You can still specify compilers with `foo %gcc`, in which case `gcc` will be used to
satisfy any `c`, `cxx`, and `fortran` dependencies of `foo`, but you can also be
specific about the compiler that should be used for each language. To mix, e.g., `clang`
and `gfortran`, you can now use *virtual assignment* like so:

```console
spack install foo %c,cxx=gcc %fortran=gfortran
```

This says to use `gcc` for `c` and `cxx`, and `gfortran` for `fortran`.
It is functionally equivalent to the already supported edge attribute syntax:

```
spack install foo %[virtuals=c,cxx] gcc %[virtuals=fortran] gfortran
```

But, virtual assignment is more legible. We use it as the default formatting for virtual
edge attributes, and we print it in the output of `spack spec`, `spack find`, etc. For
example:

```console
> spack spec zlib
 -   zlib@1.3.1+optimize+pic+shared build_system=makefile arch=darwin-sequoia-m1 %c,cxx=apple-clang@16.0.0
[e]      ^apple-clang@16.0.0 build_system=bundle arch=darwin-sequoia-m1
 -       ^compiler-wrapper@1.0 build_system=generic arch=darwin-sequoia-m1
[+]      ^gmake@4.4.1~guile build_system=generic arch=darwin-sequoia-m1 %c=apple-clang@16.0.0
[+]          ^compiler-wrapper@1.0 build_system=generic arch=darwin-sequoia-m1
```

You can see above that only `zlib` and `gmake` are compiled, and `gmake` uses only `c`.
The other nodes are either external, and we cannot detect the compiler (`apple-clang`)
or they are not compiled (`compiler-wrapper` is a shell script).

### Toolchains

Spack now has a concept of a "toolchain", which can be configured in `toolchains.yaml`.
A toolchain is an alias for common dependencies, flags, and other spec properties that
you can attach to a node in a graph with `%`.

Toolchains are versatile and composable as they are simply aliases for regular specs.
You can use them to represent mixed compiler combinations, compiler/MPI/numerical
library groups, particular runtime libraries, and flags -- all to be applied together.
This allows you to do with compiler dependencies what we used to do with
`compilers.yaml`, and more.

Example mixed clang/gfortran toolchain:

```yaml
toolchains:
  clang_gfortran:
    - spec: %c=clang
      when: %c
    - spec: %cxx=clang
      when: %cxx
    - spec: %fortran=gcc
      when: %fortran
    - spec: cflags="-O3 -g"
    - spec: cxxflags="-O3 -g"
    - spec: fflags="-O3 -g"
```

This enables you to write `spack install foo %clang_gfortran`, and Spack will resolve
the `%clang_gfortran` toolchain to include the dependencies and flags listed in
`toolchains.yaml`.

You could also couple the intel compilers with `mvapich2` like so:

```yaml
toolchains:
  intel_mvapich2:
    - spec: %c=intel-oneapi-compilers @2025.1.1
      when: %c
    - spec: %cxx=intel-oneapi-compilers @2025.1.1
      when: %cxx
    - spec: %fortran=intel-oneapi-compilers @2025.1.1
      when: %fortran
    - spec: %mpi=mvapich2 @2.3.7-1 +cuda
      when: %mpi
```

The `when:` conditions here ensure that toolchain constraints are only applied when
needed. See the
[toolchains documentation](https://spack.readthedocs.io/en/latest/advanced_topics.html#defining-and-using-toolchains)
or #50481 for details.

### Ordering of variants and compilers now matters

In Spack `v0.x`, these two specs parse the same:

```
pkg %gcc +foo
pkg +foo %gcc
```

The `+foo` variant applies to `pkg` in either case. In Spack `v1.0`, there is a breaking
change, and `+foo` in `pkg %gcc +foo` now applies to `gcc`, since `gcc` is a normal
package. This ensures we have the following symmetry:

```
pkg +foo %dep +bar  # `pkg +foo` depends on `dep +bar` directly
pkg +foo ^dep +bar  # `pkg +foo` depends on `dep +bar` directly or transitively
```

In Spack `v1.0` you may get errors at concretization time if `+foo` is not a variant of
`gcc` in specs like`%pkg %gcc +foo`.

You can use the `spack style --spec-strings` command to update `package.py` files,
`spack.yaml` files:

  ```shell
  # dry run
  spack style --spec-strings $(git ls-files)  # if you have a git repo
  spack style --spec-strings spack.yaml  # environments
  ```

  ```shell
  # use --fix to perform the changes listed by the dry run
  spack style --fix --spec-strings $(git ls-files)
  spack style --fix --spec-strings spack.yaml
  ```

  See #49808, #49438, #49439 for details.

## Additional Major Features

### Concurrent Package Builds

This release has completely reworked Spack's build scheduler, and it adds a `-p`/
`--concurrent-packages` argument to `spack install`, which can greatly accelerate builds
with many packages. You can use it in combination with `spack install -j`. For example,
this command:

```
spack install -p 4 -j 16
```

runs up to 4 package builds at once, each with up to 16 make jobs. The default for
`--concurrent-packages` is currently 1, so you must enable this feature yourself, either
on the command line or by setting `config:concurrent_packages` (#50856):

```yaml
config:
  concurrent_packages: 1
```

As before, you can run `spack install` on multiple nodes in a cluster, if the filesystem
where Spack's `install_tree` is located supports locking.

We will make concurrent package builds the default in `1.1`, when we plan to include
support for `gmake`'s jobserver protocol and for line-synced output. Currently, setting
`-p` higher than 1 can make Spack's output difficult to read.

### Content-addressed build caches

Spack `v1.0` changes the format of build caches to address a number of scaling and
consistency issues with our old (aging) buildcache layout. The new buildcache format is
content-addressed and enables us to make many operations atomic (and therefore safer).
It is also more extensible than the old buildcache format and can enable features like
split debug info and different signing methods in the future. See #48713 for more
details.

Spack `v1.0` can still read, but not write to, the old build caches. The new build cache
format is *not* backward compatible with the old format, *but* you can have a new build
cache and an old build cache coexist beside each other. If you push to an old build
cache, new binaries will start to show up in the new format.

You can migrate an old buildcache to the new format using the `spack buildcache migrate`
command. It is nondestructive and can migrate an old build cache to a new one in-place.
That is, it creates the new buildcache within the same directory, alongside the old
buildcache.

As with other major changes, the old buildcache format is deprecated in `v1.0`, but will
not be removed for at least a year.

### Better provenance and mirroring for git

Spack now resolves and preserves the commit of any git-based version at concretization
time, storing the precise commit built on the Spec in a reserved `commit` variant. This
allows us to better reproduce git builds. See #48702 for details.

Historically, Spack has only stored the ref name, e.g. the branch or tag, for git
versions that did not already contain full commits. Now we can know exactly what was
built regardless of how it was fetched.

As a consequence of this change, mirroring git repositories is also more robust. See
#50604, #50906 for details.

### Environment variables in environments

You can now specify environment variables in your environment that should be set on
activation (and unset on deactivation):

```yaml
spack:
  specs:
    - cmake%gcc
  env_vars:
    set:
      MY_FAVORITE_VARIABLE: "TRUE"
```

The syntax allows the same modifications that are allowed for modules: `set:`, `unset:`,
`prepend_path:`, `append_path:`, etc.

See [the docs](https://spack.readthedocs.io/en/latest/env_vars_yaml.html or #47587 for more.

### Better include functionality

Spack allows you to include local or remote configuration files through `include.yaml`,
and includes can be optional (i.e. include them only if they exist) or conditional (only
include them under certain conditions:

```yaml
spack:
  include:
  - /path/to/a/required/config.yaml
  - path: /path/to/$os/$target/config
    optional: true
  - path: /path/to/os-specific/config-dir
    when: os == "ventura"
```

You can use this in an environment, or in an `include.yaml` in an existing configuration
scope. Included configuration files are required *unless* they are explicitly optional
or the entry's condition evaluates to `false`. Optional includes are specified with the
`optional` clause and conditional ones with the ``when`` clause.

Conditionals use the same syntax as
[spec list references](https://spack.readthedocs.io/en/latest/environments.html#spec-list-references)
The [docs on `include.yaml`](https://spack.readthedocs.io/en/latest/include_yaml.html)
have more information. You can also look at #48784.


## New commands and options
* `spack repo update` will pull the latest packages (#50868, #50997)
* `spack style --spec-strings` fixes old configuration file and packages (#49485)
* `spack repo migrate`: migrates old repositories to the new layout (#50507)
* `spack ci` no longer has a `--keep-stage` flag (#49467)
* The new `spack config scopes` subcommand will list active configuration scopes (#41455, #50703)
* `spack cd --repo <namespace>` (#50845)
* `spack location --repo <namespace>` (#50845)
* `--force` is now a common argument for all commands that do concretization (#48838)

## Notable refactors

* All of Spack is now in one top-level `spack` Python package
  * The `spack_installable` package is gone as it's no longer needed (#50996)
  * The top-level `llnl` package has been moved to `spack.llnl` and will likely be
    refactored more later (#50989)
  * Vendored dependencies that were previously in `_vendoring` are now in `spack.vendor` (#51005)

* Increased determinism when generating inputs for the ASP solver, leading to more
  consistent concretization results (#49471)

* Added fast, stable spec comparison, which also increases determinism of concretizer
  inputs, and more consistent results (#50625)

* Test deps are now part of the DAG hash, so builds with tests enabled will (correctly)
  have different hashes from builds without tests enabled (#48936)

* `spack spec` in an environment or on the command line will show unified output with
  the specs provided as roots (#47574)

* users can now set a timeout in `concretizer.yaml` in case they frequently hit long
  solves (#47661)

* GoPackage: respect `-j`` concurrency (#48421)

* We are using static analysis to speed up concretization (#48729)

## Documentation

We have overhauled a number of sections of the documentation.

* The basics section of the documentation has been reorganized and updated (#50932)

* The [packaging guide](https://spack.readthedocs.io/en/latest/packaging_guide_creation.html)
  has been rewritten and broken into four separate, logically ordered sections (#50884).

* As mentioned above the entire
  [`spack.package` API](https://spack.readthedocs.io/en/latest/package_api.html) has
  been documented and consolidated to one package (#51010)

## Notable Bugfixes

* A race that would cause timeouts in certain parallel builds has been fixed. Every
  build now stages its own patches and cannot fight over them (causing a timeout) with
  other builds (#50697)
* The `command_line` scope is now *always* the top level. Previously environments could
  override command line settings (#48255)
* `setup-env.csh` is now hardened to avoid conflicts with user aliases (#49670)

## Additional deprecations, removals, and breaking changes

1. `spec["pkg"]` searches only direct dependencies and transitive link/run dependencies,
   ordered by depth. This avoids situations where we pick up unwanted deps of build/test
   deps. To reach those, you need to do `spec["build_dep"]["pkg"]` explicitly (#49016).

2. `spec["mpi"]` no longer works to refer to `spec` itself on specs like `openmpi` and
   `mpich` that could provide `mpi`. We only find `"mpi"` if it is provided by some
   dependency (see #48984).

3. We have removed some long-standing internal API methods on `spack.spec.Spec` so that
   we can decouple internal modules in the Spack code. `spack.spec` was including too
   many different parts of Spack.
  * `Spec.concretize()` and `Spec.concretized()` have been removed. Use
    `spack.concretize.concretize_one(spec)` instead (#47971, #47978)
  * `Spec.is_virtual`` is now spack.repo.PATH.is_virtual (#48986)
  * `Spec.virtual_dependencies` has been removed (#49079)

4. #50603: Platform config scopes are now opt-in. If you want to use subdirectories like
   `darwin` or `linux` in your scopes, you'll need to include them explicitly in an
   `include.yaml` or in your `spack.yaml` file, like so:

    ```yaml
    include:
      - include: "${platform}"
        optional: true
    ```

5. #48488, #48502: buildcache entries created with Spack 0.19 and older using `spack
   buildcache create --rel` will no longer be relocated upon install. These old binaries
   should continue to work, except when they are installed with different
   `config:install_tree:projections` compared to what they were built with. Similarly,
   buildcache entries created with Spack 0.15 and older that contain long shebang lines
   wrapped with sbang will no longer be relocated.

6. #50462: the `package.py` globals `std_cmake_args`, `std_pip_args`, `std_meson_args`
   were removed. They were deprecated in Spack 0.23. Use `CMakeBuilder.std_args(pkg)`,
   `PythonPipBuilder.std_args(pkg)` and `MesonBuilder.std_args(pkg)` instead.

7. #50605, #50616: If you were using `update_external_dependencies()` in your private
   packages, note that it is going away in 1.0 to get it out of the package API. It is
   instead being moved into the concretizer, where it can change in the future, when we
   have a better way to deal with dependencies of externals, without breaking the
   package API. We suspect that nobody was doing this, but it's technically a breaking
   change.

8. #48838: Two breaking command changes:
    * `spack install` no longer has a `-f` / `--file` option --
      write `spack install ./path/to/spec.json` instead.
    * `spack mirror create` no longer has a short `-f` option --
      use `spack mirror create --file` instead.

9. We no longer support the PGI compilers. They have been replaced by `nvhpc` (#47195)

10. Python 3.8 is deprecated in the Python package, as it is EOL (#46913)

11. The `target=fe` / `target=frontend` and `target=be` / `target=backend` targets from
    Spack's orignal compilation model for cross-compiled Cray and BlueGene systems are
    now deprecated (#47756)

## Spack community stats

* 2,276 commits updated package recipes
* 8,499 total packages, 214 new since v0.23.0
* 372 people contributed to this release
* 363 committers to packages
* 63 committers to core


# v0.23.1 (2025-02-19)

## Bugfixes
- Fix a correctness issue of `ArchSpec.intersects` (#48741)
- Make `extra_attributes` order independent in Spec hashing (#48615, #48854)
- Fix issue where system proxy settings were not respected in OCI build caches (#48783)
- Fix an issue where the `--test` concretizer flag was not forwarded correctly (#48417)
- Fix an issue where `codesign` and `install_name_tool` would not preserve hardlinks on
  Darwin (#47808)
- Fix an issue on Darwin where codesign would run on unmodified binaries (#48568)
- Patch configure scripts generated with libtool < 2.5.4, to avoid redundant flags when
  creating shared libraries on Darwin (#48671)
- Fix issue related to mirror URL paths on Windows (#47898)
- Esnure proper UTF-8 encoding/decoding in logging (#48005)
- Fix issues related to `filter_file` (#48038, #48108)
- Fix issue related to creating bootstrap source mirrors (#48235)
- Fix issue where command line config arguments were not always top level (#48255)
- Fix an incorrect typehint of `concretized()` (#48504)
- Improve mention of next Spack version in warning (#47887)
- Tests: fix forward compatibility with Python 3.13 (#48209)
- Docs: encourage use of `--oci-username-variable` and `--oci-password-variable` (#48189)
- Docs: ensure Getting Started has bootstrap list output in correct place (#48281)
- CI: allow GitHub actions to run on forks of Spack with different project name (#48041)
- CI: make unit tests work on Ubuntu 24.04 (#48151)
- CI: re-enable cray pipelines (#47697)

## Package updates
- `qt-base`: fix rpath for dependents (#47424)
- `gdk-pixbuf`: fix outdated URL (#47825)


# v0.23.0 (2024-11-13)

`v0.23.0` is a major feature release.

We are planning to make this the last major release before Spack `v1.0`
in June 2025. Alongside `v0.23`, we will be making pre-releases (alpha,
beta, etc.)  of `v1.0`, and we encourage users to try them and send us
feedback, either on GitHub or on Slack. You can track the road to
`v1.0` here:

  * https://github.com/spack/spack/releases
  * https://github.com/spack/spack/discussions/30634

## Features in this Release

1. **Language virtuals**

   Your packages can now explicitly depend on the languages they require.
   Historically, Spack has considered C, C++, and Fortran compiler
   dependencies to be implicit. In `v0.23`, you should ensure that
   new packages add relevant C, C++, and Fortran dependencies like this:

   ```python
   depends_on("c", type="build")
   depends_on("cxx", type="build")
   depends_on("fortran", type="build")
   ```

   We encourage you to add these annotations to your packages now, to prepare
   for Spack `v1.0.0`. In `v1.0.0`, these annotations will be necessary for
   your package to use C, C++, and Fortran compilers. Note that you should
   *not* add language dependencies to packages that don't need them, e.g.,
   pure python packages.

   We have already auto-generated these dependencies for packages in the
   `builtin` repository (see #45217), based on the types of source files
   present in each package's source code. We *may* have added too many or too
   few language dependencies, so please submit pull requests to correct
   packages if you find that the language dependencies are incorrect.

   Note that we have also backported support for these dependencies to
   `v0.21.3` and `v0.22.2`, to make all of them forward-compatible with
   `v0.23`. This should allow you to move easily between older and newer Spack
   releases without breaking your packages.

2. **Spec splicing**

   We are working to make binary installation more seamless in Spack. `v0.23`
   introduces "splicing", which allows users to deploy binaries using local,
   optimized versions of a binary interface, even if they were not built with
   that interface. For example, this would allow you to build binaries in the
   cloud using `mpich` and install them on a system using a local, optimized
   version of `mvapich2` *without rebuilding*. Spack preserves full provenance
   for the installed packages and knows that they were built one way but
   deployed another.

   Our intent is to leverage this across many key HPC binary packages,
   e.g. MPI, CUDA, ROCm, and libfabric.

   Fundamentally, splicing allows Spack to redeploy an existing spec with
   different dependencies than how it was built. There are two interfaces to
   splicing.

   a. Explicit Splicing

      #39136 introduced the explicit splicing interface. In the
      concretizer config, you can specify a target spec and a replacement
      by hash.

      ```yaml
      concretizer:
        splice:
          explicit:
          - target: mpi
            replacement: mpich/abcdef
      ```

      Here, every installation that would normally use the target spec will
      instead use its replacement. Above, any spec using *any* `mpi` will be
      spliced to depend on the specific `mpich` installation requested. This
      *can* go wrong if you try to replace something built with, e.g.,
      `openmpi` with `mpich`, and it is on the user to ensure ABI
      compatibility between target and replacement specs. This currently
      requires some expertise to use, but it will allow users to reuse the
      binaries they create across more machines and environments.

   b. Automatic Splicing (experimental)

      #46729 introduced automatic splicing. In the concretizer config, enable
      automatic splicing:

      ```yaml
      concretizer:
        splice:
          automatic: true
      ```

      or run:

      ```console
      spack config add concretizer:splice:automatic:true
      ```

      The concretizer will select splices for ABI compatibility to maximize
      package reuse. Packages can denote ABI compatibility using the
      `can_splice` directive. No packages in Spack yet use this directive, so
      if you want to use this feature you will need to add `can_splice`
      annotations to your packages. We are working on ways to add more ABI
      compatibility information to the Spack package repository, and this
      directive may change in the future.

   See the documentation for more details:
   * https://spack.readthedocs.io/en/latest/build_settings.html#splicing
   * https://spack.readthedocs.io/en/latest/packaging_guide.html#specifying-abi-compatibility

3. Broader variant propagation

   Since #42931, you can specify propagated variants like `hdf5
   build_type==RelWithDebInfo` or `trilinos ++openmp` to propagate a variant
   to all dependencies for which it is relevant. This is valid *even* if the
   variant does not exist on the package or its dependencies.

   See https://spack.readthedocs.io/en/latest/basic_usage.html#variants.

4. Query specs by namespace

   #45416 allows a package's namespace (indicating the repository it came from)
   to be treated like a variant. You can request packages from particular repos
   like this:

   ```console
   spack find zlib namespace=builtin
   spack find zlib namespace=myrepo
   ```

   Previously, the spec syntax only allowed namespaces to be prefixes of spec
   names, e.g. `builtin.zlib`. The previous syntax still works.

5. `spack spec` respects environment settings and `unify:true`

   `spack spec` did not previously respect environment lockfiles or
   unification settings, which made it difficult to see exactly how a spec
   would concretize within an environment. Now it does, so the output you get
   with `spack spec` will be *the same* as what your environment will
   concretize to when you run `spack concretize`. Similarly, if you provide
   multiple specs on the command line with `spack spec`, it will concretize
   them together if `unify:true` is set.

   See #47556 and #44843.

6. Less noisy `spack spec` output

   `spack spec` previously showed output like this:

   ```console
    > spack spec /v5fn6xo
    Input spec
    --------------------------------
     -   /v5fn6xo

    Concretized
    --------------------------------
    [+]  openssl@3.3.1%apple-clang@16.0.0~docs+shared arch=darwin-sequoia-m1
    ...
   ```

   But the input spec is redundant, and we know we run `spack spec` to concretize
   the input spec. `spack spec` now *only* shows the concretized spec. See #47574.

7. Better output for `spack find -c`

   In an environmnet, `spack find -c` lets you search the concretized, but not
   yet installed, specs, just as you would the installed ones. As with `spack
   spec`, this should make it easier for you to see what *will* be built
   before building and installing it. See #44713.

8. `spack -C <env>`: use an environment's configuration without activation

   Spack environments allow you to associate:
   1. a set of (possibly concretized) specs, and
   2. configuration

   When you activate an environment, you're using both of these. Previously, we
   supported:
   * `spack -e <env>` to run spack in the context of a specific environment, and
   * `spack -C <directory>` to run spack using a directory with configuration files.

   You can now also pass an environment to `spack -C` to use *only* the environment's
   configuration, but not the specs or lockfile. See #45046.

## New commands, options, and directives

* The new `spack env track` command (#41897) takes a non-managed Spack
  environment and adds a symlink to Spack's `$environments_root` directory, so
  that it will be included for reference counting for commands like `spack
  uninstall` and `spack gc`. If you use free-standing directory environments,
  this is useful for preventing Spack from removing things required by your
  environments. You can undo this tracking with the `spack env untrack`
  command.

* Add `-t` short option for `spack --backtrace` (#47227)

  `spack -d / --debug` enables backtraces on error, but it can be very
  verbose, and sometimes you just want the backtrace. `spack -t / --backtrace`
  provides that option.

* `gc`: restrict to specific specs (#46790)

  If you only want to garbage-collect specific packages, you can now provide
  them on the command line. This gives users finer-grained control over what
  is uninstalled.

* oci buildcaches now support `--only=package`. You can now push *just* a
  package and not its dependencies to an OCI registry. This allows dependents
  of non-redistributable specs to be stored in OCI registries without an
  error. See #45775.

## Notable refactors
* Variants are now fully conditional

  The `variants` dictionary on packages was previously keyed by variant name,
  and allowed only one definition of any given variant. Spack is now smart
  enough to understand that variants may have different values and defaults
  for different versions. For example, `warpx` prior to `23.06` only supported
  builds for one dimensionality, and newer `warpx` versions could be built
  with support for many different dimensions:

  ```python
  variant(
      "dims",
      default="3",
      values=("1", "2", "3", "rz"),
      multi=False,
      description="Number of spatial dimensions",
      when="@:23.05",
  )
  variant(
      "dims",
      default="1,2,rz,3",
      values=("1", "2", "3", "rz"),
      multi=True,
      description="Number of spatial dimensions",
      when="@23.06:",
  )
  ```

  Previously, the default for the old version of `warpx` was not respected and
  had to be specified manually. Now, Spack will select the right variant
  definition for each version at concretization time. This allows variants to
  evolve more smoothly over time. See #44425 for details.

## Highlighted bugfixes

1. Externals no longer override the preferred provider (#45025).

   External definitions could interfere with package preferences. Now, if
   `openmpi` is the preferred `mpi`, and an external `mpich` is defined, a new
   `openmpi` *will* be built if building it is possible. Previously we would
   prefer `mpich` despite the preference.

2. Composable `cflags` (#41049).

   This release fixes a longstanding bug that concretization would fail if
   there were different `cflags` specified in `packages.yaml`,
   `compilers.yaml`, or on `the` CLI. Flags and their ordering are now tracked
   in the concretizer and flags from multiple sources will be merged.

3. Fix concretizer Unification for included environments (#45139).

## Deprecations, removals, and syntax changes

1. The old concretizer has been removed from Spack, along with the
   `config:concretizer` config option. Spack will emit a warning if the option
   is present in user configuration, since it now has no effect. Spack now
   uses a simpler bootstrapping mechanism, where a JSON prototype is tweaked
   slightly to get an initial concrete spec to download. See #45215.

2. Best-effort expansion of spec matrices has been removed. This feature did
   not work with the "new" ASP-based concretizer, and did not work with
   `unify: True` or `unify: when_possible`. Use the
   [exclude key](https://spack.readthedocs.io/en/latest/environments.html#spec-matrices)
   for the environment to exclude invalid components, or use multiple spec
   matrices to combine the list of specs for which the constraint is valid and
   the list of specs for which it is not. See #40792.

3. The old Cray `platform` (based on Cray PE modules) has been removed, and
   `platform=cray` is no longer supported. Since `v0.19`, Spack has handled
   Cray machines like Linux clusters with extra packages, and we have
   encouraged using this option to support Cray. The new approach allows us to
   correctly handle Cray machines with non-SLES operating systems, and it is
   much more reliable than making assumptions about Cray modules. See the
   `v0.19` release notes and #43796 for more details.

4. The `config:install_missing_compilers` config option has been deprecated,
   and it is a no-op when set in `v0.23`. Our new compiler dependency model
   will replace it with a much more reliable and robust mechanism in `v1.0`.
   See #46237.

5. Config options that deprecated in `v0.21` have been removed in `v0.23`. You
   can now only specify preferences for `compilers`, `targets`, and
   `providers` globally via the `packages:all:` section. Similarly, you can
   only specify `versions:` locally for a specific package. See #44061 and
   #31261 for details.

6. Spack's old test interface has been removed (#45752), having been
   deprecated in `v0.22.0` (#34236). All `builtin` packages have been updated
   to use the new interface. See the [stand-alone test documentation](
   https://spack.readthedocs.io/en/latest/packaging_guide.html#stand-alone-tests)

7. The `spack versions --safe-only` option, deprecated since `v0.21.0`, has
   been removed. See #45765.

* The `--dependencies` and `--optimize` arguments to `spack ci` have been
  deprecated. See #45005.

## Binary caches
1. Public binary caches now include an ML stack for Linux/aarch64 (#39666)We
   now build an ML stack for Linux/aarch64 for all pull requests and on
   develop. The ML stack includes both CPU-only and CUDA builds for Horovod,
   Hugging Face, JAX, Keras, PyTorch,scikit-learn, TensorBoard, and
   TensorFlow, and related packages. The CPU-only stack also includes XGBoost.
   See https://cache.spack.io/tag/develop/?stack=ml-linux-aarch64-cuda.

2. There is also now an stack of developer tools for macOS (#46910), which is
   analogous to the Linux devtools stack. You can use this to avoid building
   many common build dependencies. See
   https://cache.spack.io/tag/develop/?stack=developer-tools-darwin.

## Architecture support
* archspec has been updated to `v0.2.5`, with support for `zen5`
* Spack's CUDA package now supports the Grace Hopper `9.0a` compute capability (#45540)

## Windows
* Windows bootstrapping: `file` and `gpg` (#41810)
* `scripts` directory added to PATH on Windows for python extensions (#45427)
* Fix `spack load --list` and `spack unload` on Windows (#35720)

## Other notable changes
* Bugfix: `spack find -x` in environments (#46798)
* Spec splices are now robust to duplicate nodes with the same name in a spec (#46382)
* Cache per-compiler libc calculations for performance (#47213)
* Fixed a bug in external detection for openmpi (#47541)
* Mirror configuration allows username/password as environment variables (#46549)
* Default library search caps maximum depth (#41945)
* Unify interface for `spack spec` and `spack solve` commands (#47182)
* Spack no longer RPATHs directories in the default library search path (#44686)
* Improved performance of Spack database (#46554)
* Enable package reuse for packages with versions from git refs (#43859)
* Improved handling for `uuid` virtual on macos (#43002)
* Improved tracking of task queueing/requeueing in the installer (#46293)

## Spack community stats

* Over 2,000 pull requests updated package recipes
* 8,307 total packages, 329 new since `v0.22.0`
    * 140 new Python packages
    * 14 new R packages
* 373 people contributed to this release
    * 357 committers to packages
    * 60 committers to core


# v0.22.2 (2024-09-21)

## Bugfixes
- Forward compatibility with Spack 0.23 packages with language dependencies (#45205, #45191)
- Forward compatibility with `urllib` from Python 3.12.6+ (#46453, #46483)
- Bump vendored `archspec` for better aarch64 support (#45721, #46445)
- Support macOS Sequoia (#45018, #45127)
- Fix regression in `{variants.X}` and `{variants.X.value}` format strings (#46206)
- Ensure shell escaping of environment variable values in load and activate commands (#42780)
- Fix an issue where `spec[pkg]` considers specs outside the current DAG (#45090)
- Do not halt concretization on unknown variants in externals (#45326)
- Improve validation of `develop` config section (#46485)
- Explicitly disable `ccache` if turned off in config, to avoid cache pollution (#45275)
- Improve backwards compatibility in `include_concrete` (#45766)
- Fix issue where package tags were sometimes repeated (#45160)
- Make `setup-env.sh` "sourced only" by dropping execution bits (#45641)
- Make certain source/binary fetch errors recoverable instead of a hard error (#45683)
- Remove debug statements in package hash computation (#45235)
- Remove redundant clingo warnings (#45269)
- Remove hard-coded layout version (#45645)
- Do not initialize previous store state in `use_store` (#45268)
- Docs improvements (#46475)

## Package updates
- `chapel` major update (#42197, #44931, #45304)

# v0.22.1 (2024-07-04)

## Bugfixes
- Fix reuse of externals on Linux (#44316)
- Ensure parent gcc-runtime version >= child (#44834, #44870)
- Ensure the latest gcc-runtime is rpath'ed when multiple exist among link deps (#44219)
- Improve version detection of glibc (#44154)
- Improve heuristics for solver (#44893, #44976, #45023)
- Make strong preferences override reuse (#44373)
- Reduce verbosity when C compiler is missing (#44182)
- Make missing ccache executable an error when required (#44740)
- Make every environment view containing `python` a `venv` (#44382)
- Fix external detection for compilers with os but no target (#44156)
- Fix version optimization for roots (#44272)
- Handle common implementations of pagination of tags in OCI build caches (#43136)
- Apply fetched patches to develop specs (#44950)
- Avoid Windows wrappers for filesystem utilities on non-Windows (#44126)
- Fix issue with long filenames in build caches on Windows (#43851)
- Fix formatting issue in `spack audit` (#45045)
- CI fixes (#44582, #43965, #43967, #44279, #44213)

## Package updates
- protobuf: fix 3.4:3.21 patch checksum (#44443)
- protobuf: update hash for patch needed when="@3.4:3.21" (#44210)
- git: bump v2.39 to 2.45; deprecate unsafe versions (#44248)
- gcc: use -rpath {rpath_dir} not -rpath={rpath dir} (#44315)
- Remove mesa18 and libosmesa (#44264)
- Enforce consistency of `gl` providers (#44307)
- Require libiconv for iconv (#44335, #45026).
  Notice that glibc/musl also provide iconv, but are not guaranteed to be
  complete. Set `packages:iconv:require:[glibc]` to restore the old behavior.
- py-matplotlib: qualify when to do a post install (#44191)
- rust: fix v1.78.0 instructions (#44127)
- suite-sparse: improve setting of the `libs` property (#44214)
- netlib-lapack: provide blas and lapack together (#44981)

# v0.22.0 (2024-05-12)

`v0.22.0` is a major feature release.

## Features in this release

1. **Compiler dependencies**

    We are in the process of making compilers proper dependencies in Spack, and a number
    of changes in `v0.22` support that effort. You may notice nodes in your dependency
    graphs for compiler runtime libraries like `gcc-runtime` or `libgfortran`, and you
    may notice that Spack graphs now include `libc`. We've also begun moving compiler
    configuration from `compilers.yaml` to `packages.yaml` to make it consistent with
    other externals. We are trying to do this with the least disruption possible, so
    your existing `compilers.yaml` files should still work. We expect to be done with
    this transition by the `v0.23` release in November.

    * #41104: Packages compiled with `%gcc` on Linux, macOS and FreeBSD now depend on a
      new package `gcc-runtime`, which contains a copy of the shared compiler runtime
      libraries. This enables gcc runtime libraries to be installed and relocated when
      using a build cache. When building minimal Spack-generated container images it is
      no longer necessary to install libgfortran, libgomp etc. using the system package
      manager.

    * #42062: Packages compiled with `%oneapi` now depend on a new package
      `intel-oneapi-runtime`. This is similar to `gcc-runtime`, and the runtimes can
      provide virtuals and compilers can inject dependencies on virtuals into compiled
      packages. This allows us to model library soname compatibility and allows
      compilers like `%oneapi` to provide virtuals like `sycl` (which can also be
      provided by standalone libraries). Note that until we have an agreement in place
      with intel, Intel packages are marked `redistribute(source=False, binary=False)`
      and must be downloaded outside of Spack.

    * #43272: changes to the optimization criteria of the solver improve the hit-rate of
      buildcaches by a fair amount. The solver more relaxed compatibility rules and will
      not try to strictly match compilers or targets of reused specs. Users can still
      enforce the previous strict behavior with `require:` sections in `packages.yaml`.
      Note that to enforce correct linking, Spack will *not* reuse old `%gcc` and
      `%oneapi` specs that do not have the runtime libraries as a dependency.

    * #43539: Spack will reuse specs built with compilers that are *not* explicitly
      configured in `compilers.yaml`. Because we can now keep runtime libraries in build
      cache, we do not require you to also have a local configured compiler to *use* the
      runtime libraries. This improves reuse in buildcaches and avoids conflicts with OS
      updates that happen underneath Spack.

    * #43190: binary compatibility on `linux` is now based on the `libc` version,
      instead of on the `os` tag. Spack builds now detect the host `libc` (`glibc` or
      `musl`) and add it as an implicit external node in the dependency graph. Binaries
      with a `libc` with the same name and a version less than or equal to that of the
      detected `libc` can be reused. This is only on `linux`, not `macos` or `Windows`.

    * #43464: each package that can provide a compiler is now detectable using `spack
      external find`. External packages defining compiler paths are effectively used as
      compilers, and `spack external find -t compiler` can be used as a substitute for
      `spack compiler find`. More details on this transition are in
      [the docs](https://spack.readthedocs.io/en/latest/getting_started.html#manual-compiler-configuration)

2. **Improved `spack find` UI for Environments**

   If you're working in an environment, you likely care about:

   * What are the roots
   * Which ones are installed / not installed
   * What's been added that still needs to be concretized

    We've tweaked `spack find` in environments to show this information much more
    clearly. Installation status is shown next to each root, so you can see what is
    installed. Roots are also shown in bold in the list of installed packages. There is
    also a new option for `spack find -r` / `--only-roots` that will only show env
    roots, if you don't want to look at all the installed specs.

    More details in #42334.

3. **Improved command-line string quoting**

   We are making some breaking changes to how Spack parses specs on the CLI in order to
   respect shell quoting instead of trying to fight it. If you (sadly) had to write
   something like this on the command line:

    ```
    spack install zlib cflags=\"-O2 -g\"
    ```

    That will now result in an error, but you can now write what you probably expected
    to work in the first place:

    ```
    spack install zlib cflags="-O2 -g"
    ```

    Quoted can also now include special characters, so you can supply flags like:

    ```
    spack install zlib ldflags='-Wl,-rpath=$ORIGIN/_libs'
    ```

    To reduce ambiguity in parsing, we now require that you *not* put spaces around `=`
    and `==` when for flags or variants. This would not have broken before but will now
    result in an error:

    ```
    spack install zlib cflags = "-O2 -g"
    ```

    More details and discussion in #30634.

4. **Revert default `spack install` behavior to `--reuse`**

   We changed the default concretizer behavior from `--reuse` to `--reuse-deps` in
   #30990 (in `v0.20`), which meant that *every* `spack install` invocation would
   attempt to build a new version of the requested package / any environment roots.
   While this is a common ask for *upgrading* and for *developer* workflows, we don't
   think it should be the default for a package manager.

   We are going to try to stick to this policy:
   1. Prioritize reuse and build as little as possible by default.
   2. Only upgrade or install duplicates if they are explicitly asked for, or if there
      is a known security issue that necessitates an upgrade.

   With the install command you now have three options:

   * `--reuse` (default): reuse as many existing installations as possible.
   * `--reuse-deps` / `--fresh-roots`: upgrade (freshen) roots but reuse dependencies if possible.
   * `--fresh`: install fresh versions of requested packages (roots) and their dependencies.

   We've also introduced `--fresh-roots` as an alias for `--reuse-deps` to make it more clear
   that it may give you fresh versions. More details in #41302 and #43988.

5. **More control over reused specs**

   You can now control which packages to reuse and how. There is a new
   `concretizer:reuse` config option, which accepts the following properties:

   - `roots`: `true` to reuse roots, `false` to reuse just dependencies
   - `exclude`: list of constraints used to select which specs *not* to reuse
   - `include`: list of constraints used to select which specs *to* reuse
   - `from`: list of sources for reused specs (some combination of `local`,
     `buildcache`, or `external`)

   For example, to reuse only specs compiled with GCC, you could write:

   ```yaml
   concretizer:
      reuse:
        roots: true
        include:
        - "%gcc"
   ```

   Or, if `openmpi` must be used from externals, and it must be the only external used:

   ```yaml
   concretizer:
     reuse:
       roots: true
       from:
       - type: local
         exclude: ["openmpi"]
       - type: buildcache
         exclude: ["openmpi"]
       - type: external
         include: ["openmpi"]
   ```

6. **New `redistribute()` directive**

   Some packages can't be redistributed in source or binary form. We need an explicit
   way to say that in a package.

   Now there is a `redistribute()` directive so that package authors can write:

   ```python
   class MyPackage(Package):
       redistribute(source=False, binary=False)
   ```

   Like other directives, this works with `when=`:

   ```python
   class MyPackage(Package):
       # 12.0 and higher are proprietary
       redistribute(source=False, binary=False, when="@12.0:")

       # can't redistribute when we depend on some proprietary dependency
       redistribute(source=False, binary=False, when="^proprietary-dependency")
   ```

    More in #20185.

7. **New `conflict:` and `prefer:` syntax for package preferences**

   Previously, you could express conflicts and preferences in `packages.yaml` through
   some contortions with `require:`:

    ```yaml
    packages:
      zlib-ng:
        require:
        - one_of: ["%clang", "@:"]   # conflict on %clang
        - any_of: ["+shared", "@:"]  # strong preference for +shared
    ```

    You can now use `require:` and `prefer:` for a much more readable configuration:

    ```yaml
    packages:
      zlib-ng:
        conflict:
        - "%clang"
        prefer:
        - "+shared"
    ```

    See [the documentation](https://spack.readthedocs.io/en/latest/packages_yaml.html#conflicts-and-strong-preferences)
    and #41832 for more details.

8. **`include_concrete` in environments**

   You may want to build on the *concrete* contents of another environment without
   changing that environment.  You can now include the concrete specs from another
   environment's `spack.lock` with `include_concrete`:

   ```yaml
      spack:
        specs: []
        concretizer:
            unify: true
        include_concrete:
        - /path/to/environment1
        - /path/to/environment2
   ```

   Now, when *this* environment is concretized, it will bring in the already concrete
   specs from `environment1` and `environment2`, and build on top of them without
   changing them. This is useful if you have phased deployments, where old deployments
   should not be modified but you want to use as many of them as possible. More details
   in #33768.

9. **`python-venv` isolation**

   Spack has unique requirements for Python because it:
    1. installs every package in its own independent directory, and
    2. allows users to register *external* python installations.

   External installations may contain their own installed packages that can interfere
   with Spack installations, and some distributions (Debian and Ubuntu) even change the
   `sysconfig` in ways that alter the installation layout of installed Python packages
   (e.g., with the addition of a `/local` prefix on Debian or Ubuntu). To isolate Spack
   from these and other issues, we now insert a small `python-venv` package in between
   `python` and packages that need to install Python code. This isolates Spack's build
   environment, isolates Spack from any issues with an external python, and resolves a
   large number of issues we've had with Python installations.

   See #40773 for further details.

## New commands, options, and directives

* Allow packages to be pushed to build cache after install from source (#42423)
* `spack develop`: stage build artifacts in same root as non-dev builds #41373
  * Don't delete `spack develop` build artifacts after install (#43424)
* `spack find`: add options for local/upstream only (#42999)
* `spack logs`: print log files for packages (either partially built or installed) (#42202)
* `patch`: support reversing patches (#43040)
* `develop`: Add -b/--build-directory option to set build_directory package attribute (#39606)
* `spack list`: add `--namespace` / `--repo` option (#41948)
* directives: add `checked_by` field to `license()`, add some license checks
* `spack gc`: add options for environments and build dependencies (#41731)
* Add `--create` to `spack env activate` (#40896)

## Performance improvements

* environment.py: fix excessive re-reads (#43746)
* ruamel yaml: fix quadratic complexity bug  (#43745)
* Refactor to improve `spec format` speed (#43712)
* Do not acquire a write lock on the env post install if no views (#43505)
* asp.py: fewer calls to `spec.copy()` (#43715)
* spec.py: early return in `__str__`
* avoid `jinja2` import at startup unless needed (#43237)

## Other new features of note

* `archspec`: update to `v0.2.4`: support for Windows, bugfixes for `neoverse-v1` and
  `neoverse-v2` detection.
* `spack config get`/`blame`: with no args, show entire config
* `spack env create <env>`: dir if dir-like (#44024)
* ASP-based solver: update os compatibility for macOS (#43862)
* Add handling of custom ssl certs in urllib ops (#42953)
* Add ability to rename environments (#43296)
* Add config option and compiler support to reuse across OS's (#42693)
* Support for prereleases (#43140)
* Only reuse externals when configured (#41707)
* Environments: Add support for including views (#42250)

## Binary caches
* Build cache: make signed/unsigned a mirror property (#41507)
* tools stack

## Removals, deprecations, and syntax changes
* remove `dpcpp` compiler and package (#43418)
* spack load: remove --only argument (#42120)

## Notable Bugfixes
* repo.py: drop deleted packages from provider cache (#43779)
* Allow `+` in module file names (#41999)
* `cmd/python`: use runpy to allow multiprocessing in scripts (#41789)
* Show extension commands with spack -h (#41726)
* Support environment variable expansion inside module projections (#42917)
* Alert user to failed concretizations (#42655)
* shell: fix zsh color formatting for PS1 in environments (#39497)
* spack mirror create --all: include patches (#41579)

## Spack community stats

* 7,994 total packages; 525 since `v0.21.0`
    * 178 new Python packages, 5 new R packages
* 358 people contributed to this release
    * 344 committers to packages
    * 45 committers to core

# v0.21.3 (2024-10-02)

## Bugfixes
- Forward compatibility with Spack 0.23 packages with language dependencies (#45205, #45191)
- Forward compatibility with `urllib` from Python 3.12.6+ (#46453, #46483)
- Bump `archspec` to 0.2.5-dev for better aarch64 and Windows support (#42854, #44005,
  #45721, #46445)
- Support macOS Sequoia (#45018, #45127, #43862)
- CI and test maintenance (#42909, #42728, #46711, #41943, #43363)

# v0.21.2 (2024-03-01)

## Bugfixes

- Containerize: accommodate nested or pre-existing spack-env paths (#41558)
- Fix setup-env script, when going back and forth between instances (#40924)
- Fix using fully-qualified namespaces from root specs (#41957)
- Fix a bug when a required provider is requested for multiple virtuals (#42088)
- OCI buildcaches:
  - only push in parallel when forking (#42143)
  - use pickleable errors (#42160)
- Fix using sticky variants in externals (#42253)
- Fix a rare issue with conditional requirements and multi-valued variants (#42566)

## Package updates
- rust: add v1.75, rework a few variants (#41161,#41903)
- py-transformers: add v4.35.2 (#41266)
- mgard: fix OpenMP on AppleClang (#42933)

# v0.21.1 (2024-01-11)

## New features
- Add support for reading buildcaches created by Spack v0.22 (#41773)

## Bugfixes

- spack graph: fix coloring with environments (#41240)
- spack info: sort variants in --variants-by-name (#41389)
- Spec.format: error on old style format strings (#41934)
- ASP-based solver:
  - fix infinite recursion when computing concretization errors (#41061)
  - don't error for type mismatch on preferences (#41138)
  - don't emit spurious debug output (#41218)
- Improve the error message for deprecated preferences (#41075)
- Fix MSVC preview version breaking clingo build on Windows (#41185)
- Fix multi-word aliases (#41126)
- Add a warning for unconfigured compiler (#41213)
- environment: fix an issue with deconcretization/reconcretization of specs (#41294)
- buildcache: don't error if a patch is missing, when installing from binaries (#41986)
- Multiple improvements to unit-tests (#41215,#41369,#41495,#41359,#41361,#41345,#41342,#41308,#41226)

## Package updates
- root: add a webgui patch to address security issue (#41404)
- BerkeleyGW: update source urls (#38218)

# v0.21.0 (2023-11-11)

`v0.21.0` is a major feature release.

## Features in this release

1. **Better error messages with condition chaining**

   In v0.18, we added better error messages that could tell you what problem happened,
   but they couldn't tell you *why* it happened. `0.21` adds *condition chaining* to the
   solver, and Spack can now trace back through the conditions that led to an error and
   build a tree of causes potential causes and where they came from. For example:

   ```console
   $ spack solve hdf5 ^cmake@3.0.1
   ==> Error: concretization failed for the following reasons:

      1. Cannot satisfy 'cmake@3.0.1'
      2. Cannot satisfy 'cmake@3.0.1'
           required because hdf5 ^cmake@3.0.1 requested from CLI
      3. Cannot satisfy 'cmake@3.18:' and 'cmake@3.0.1
           required because hdf5 ^cmake@3.0.1 requested from CLI
           required because hdf5 depends on cmake@3.18: when @1.13:
             required because hdf5 ^cmake@3.0.1 requested from CLI
      4. Cannot satisfy 'cmake@3.12:' and 'cmake@3.0.1
           required because hdf5 depends on cmake@3.12:
             required because hdf5 ^cmake@3.0.1 requested from CLI
           required because hdf5 ^cmake@3.0.1 requested from CLI
   ```

   More details in #40173.

2. **OCI build caches**

   You can now use an arbitrary [OCI](https://opencontainers.org) registry as a build
   cache:

   ```console
   $ spack mirror add my_registry oci://user/image # Dockerhub
   $ spack mirror add my_registry oci://ghcr.io/haampie/spack-test # GHCR
   $ spack mirror set --push --oci-username ... --oci-password ... my_registry  # set login creds
   $ spack buildcache push my_registry [specs...]
   ```

   And you can optionally add a base image to get *runnable* images:

   ```console
   $ spack buildcache push --base-image ubuntu:23.04 my_registry python
   Pushed ... as [image]:python-3.11.2-65txfcpqbmpawclvtasuog4yzmxwaoia.spack

   $ docker run --rm -it [image]:python-3.11.2-65txfcpqbmpawclvtasuog4yzmxwaoia.spack
   ```

   This creates a container image from the Spack installations on the host system,
   without the need to run `spack install` from a `Dockerfile` or `sif` file. It also
   addresses the inconvenience of losing binaries of dependencies when `RUN spack
   install` fails inside `docker build`.

   Further, the container image layers and build cache tarballs are the same files. This
   means that `spack install` and `docker pull` use the exact same underlying binaries.
   If you previously used `spack install` inside of `docker build`, this feature helps
   you save storage by a factor two.

   More details in #38358.

3. **Multiple versions of build dependencies**

   Increasingly, complex package builds require multiple versions of some build
   dependencies. For example, Python packages frequently require very specific versions
   of `setuptools`, `cython`, and sometimes different physics packages require different
   versions of Python to build. The concretizer enforced that every solve was *unified*,
   i.e., that there only be one version of every package. The concretizer now supports
   "duplicate" nodes for *build dependencies*, but enforces unification through
   transitive link and run dependencies. This will allow it to better resolve complex
   dependency graphs in ecosystems like Python, and it also gets us very close to
   modeling compilers as proper dependencies.

   This change required a major overhaul of the concretizer, as well as a number of
   performance optimizations. See #38447, #39621.

4. **Cherry-picking virtual dependencies**

   You can now select only a subset of virtual dependencies from a spec that may provide
   more. For example, if you want `mpich` to be your `mpi` provider, you can be explicit
   by writing:

   ```
   hdf5 ^[virtuals=mpi] mpich
   ```

   Or, if you want to use, e.g., `intel-parallel-studio` for `blas` along with an external
   `lapack` like `openblas`, you could write:

   ```
   strumpack ^[virtuals=mpi] intel-parallel-studio+mkl ^[virtuals=lapack] openblas
   ```

   The `virtuals=mpi` is an edge attribute, and dependency edges in Spack graphs now
   track which virtuals they satisfied. More details in #17229 and #35322.

   Note for packaging: in Spack 0.21 `spec.satisfies("^virtual")` is true if and only if
   the package specifies `depends_on("virtual")`. This is different from Spack 0.20,
   where depending on a provider implied depending on the virtual provided. See #41002
   for an example where `^mkl` was being used to test for several `mkl` providers in a
   package that did not depend on `mkl`.

5. **License directive**

   Spack packages can now have license metadata, with the new `license()` directive:

   ```python
       license("Apache-2.0")
   ```

   Licenses use [SPDX identifiers](https://spdx.org/licenses), and you can use SPDX
   expressions to combine them:

   ```python
       license("Apache-2.0 OR MIT")
   ```

   Like other directives in Spack, it's conditional, so you can handle complex cases like
   Spack itself:

   ```python
      license("LGPL-2.1", when="@:0.11")
      license("Apache-2.0 OR MIT", when="@0.12:")
   ```

   More details in #39346, #40598.

6. **`spack deconcretize` command**

   We are getting close to having a `spack update` command for environments, but we're
   not quite there yet. This is the next best thing. `spack deconcretize` gives you
   control over what you want to update in an already concrete environment. If you have
   an environment built with, say, `meson`, and you want to update your `meson` version,
   you can run:

   ```console
   spack deconcretize meson
   ```

   and have everything that depends on `meson` rebuilt the next time you run `spack
   concretize`. In a future Spack version, we'll handle all of this in a single command,
   but for now you can use this to drop bits of your lockfile and resolve your
   dependencies again. More in #38803.

7. **UI Improvements**

   The venerable `spack info` command was looking shabby compared to the rest of Spack's
   UI, so we reworked it to have a bit more flair. `spack info` now makes much better
   use of terminal space and shows variants, their values, and their descriptions much
   more clearly. Conditional variants are grouped separately so you can more easily
   understand how packages are structured. More in #40998.

   `spack checksum` now allows you to filter versions from your editor, or by version
   range. It also notifies you about potential download URL changes. See #40403.

8. **Environments can include definitions**

   Spack did not previously support using `include:` with The
   [definitions](https://spack.readthedocs.io/en/latest/environments.html#spec-list-references)
   section of an environment, but now it does. You can use this to curate lists of specs
   and more easily reuse them across environments. See #33960.

9. **Aliases**

   You can now add aliases to Spack commands in `config.yaml`, e.g. this might enshrine
   your favorite args to `spack find` as `spack f`:

   ```yaml
   config:
     aliases:
       f: find -lv
   ```

   See #17229.

10. **Improved autoloading of modules**

    Spack 0.20 was the first release to enable autoloading of direct dependencies in
    module files.

    The downside of this was that `module avail` and `module load` tab completion would
    show users too many modules to choose from, and many users disabled generating
    modules for dependencies through `exclude_implicits: true`. Further, it was
    necessary to keep hashes in module names to avoid file name clashes.

    In this release, you can start using `hide_implicits: true` instead, which exposes
    only explicitly installed packages to the user, while still autoloading
    dependencies. On top of that, you can safely use `hash_length: 0`, as this config
    now only applies to the modules exposed to the user -- you don't have to worry about
    file name clashes for hidden dependencies.

   Note: for `tcl` this feature requires Modules 4.7 or higher

11. **Updated container labeling**

    Nightly Docker images from the `develop` branch will now be tagged as `:develop` and
    `:nightly`. The `:latest` tag is no longer associated with `:develop`, but with the
    latest stable release. Releases will be tagged with `:{major}`, `:{major}.{minor}`
    and `:{major}.{minor}.{patch}`. `ubuntu:18.04` has also been removed from the list of
    generated Docker images, as it is no longer supported. See #40593.

## Other new commands and directives

* `spack env activate` without arguments now loads a `default` environment that you do
  not have to create (#40756).
* `spack find -H` / `--hashes`: a new shortcut for piping `spack find` output to
  other commands (#38663)
* Add `spack checksum --verify`, fix `--add` (#38458)
* New `default_args` context manager factors out common args for directives (#39964)
* `spack compiler find --[no]-mixed-toolchain` lets you easily mix `clang` and
  `gfortran` on Linux (#40902)

## Performance improvements

* `spack external find` execution is now much faster (#39843)
* `spack location -i` now much faster on success (#40898)
* Drop redundant rpaths post install (#38976)
* ASP-based solver: avoid cycles in clingo using hidden directive (#40720)
* Fix multiple quadratic complexity issues in environments (#38771)

## Other new features of note

* archspec: update to v0.2.2, support for Sapphire Rapids, Power10, Neoverse V2 (#40917)
* Propagate variants across nodes that don't have that variant (#38512)
* Implement fish completion (#29549)
* Can now distinguish between source/binary mirror; don't ping mirror.spack.io as much (#34523)
* Improve status reporting on install (add [n/total] display) (#37903)

## Windows

This release has the best Windows support of any Spack release yet, with numerous
improvements and much larger swaths of tests passing:

* MSVC and SDK improvements (#37711, #37930, #38500, #39823, #39180)
* Windows external finding: update default paths; treat .bat as executable on Windows (#39850)
* Windows decompression: fix removal of intermediate file (#38958)
* Windows: executable/path handling (#37762)
* Windows build systems: use ninja and enable tests (#33589)
* Windows testing (#36970, #36972, #36973, #36840, #36977, #36792, #36834, #34696, #36971)
* Windows PowerShell support (#39118, #37951)
* Windows symlinking and libraries (#39933, #38599, #34701, #38578, #34701)

## Notable refactors
* User-specified flags take precedence over others in Spack compiler wrappers (#37376)
* Improve setup of build, run, and test environments (#35737, #40916)
* `make` is no longer a required system dependency of Spack (#40380)
* Support Python 3.12 (#40404, #40155, #40153)
* docs: Replace package list with packages.spack.io (#40251)
* Drop Python 2 constructs in Spack (#38720, #38718, #38703)

## Binary cache and stack updates
* e4s arm stack: duplicate and target neoverse v1 (#40369)
* Add macOS ML CI stacks (#36586)
* E4S Cray CI Stack (#37837)
* e4s cray: expand spec list (#38947)
* e4s cray sles ci: expand spec list (#39081)

## Removals, deprecations, and syntax changes
* ASP: targets, compilers and providers soft-preferences are only global (#31261)
* Parser: fix ambiguity with whitespace in version ranges (#40344)
* Module file generation is disabled by default; you'll need to enable it to use it (#37258)
* Remove deprecated "extra_instructions" option for containers (#40365)
* Stand-alone test feature deprecation postponed to v0.22 (#40600)
* buildcache push: make `--allow-root` the default and deprecate the option (#38878)

## Notable Bugfixes
* Bugfix: propagation of multivalued variants (#39833)
* Allow `/` in git versions (#39398)
* Fetch & patch: actually acquire stage lock, and many more issues (#38903)
* Environment/depfile: better escaping of targets with Git versions (#37560)
* Prevent "spack external find" to error out on wrong permissions (#38755)
* lmod: allow core compiler to be specified with a version range (#37789)

## Spack community stats

* 7,469 total packages, 303 new since `v0.20.0`
    * 150 new Python packages
    * 34 new R packages
* 353 people contributed to this release
    * 336 committers to packages
    * 65 committers to core


# v0.20.3 (2023-10-31)

## Bugfixes

- Fix a bug where `spack mirror set-url` would drop configured connection info (reverts #34210)
- Fix a minor issue with package hash computation for Python 3.12 (#40328)


# v0.20.2 (2023-10-03)

## Features in this release

Spack now supports Python 3.12 (#40155)

## Bugfixes

- Improve escaping in Tcl module files (#38375)
- Make repo cache work on repositories with zero mtime (#39214)
- Ignore errors for newer, incompatible buildcache version (#40279)
- Print an error when git is required, but missing (#40254)
- Ensure missing build dependencies get installed when using `spack install --overwrite` (#40252)
- Fix an issue where Spack freezes when the build process unexpectedly exits (#39015)
- Fix a bug where installation failures cause an unrelated `NameError` to be thrown (#39017)
- Fix an issue where Spack package versions would be incorrectly derived from git tags (#39414)
- Fix a bug triggered when file locking fails internally (#39188)
- Prevent "spack external find" to error out when a directory cannot be accessed (#38755)
- Fix multiple performance regressions in environments (#38771)
- Add more ignored modules to `pyproject.toml` for `mypy` (#38769)


# v0.20.1 (2023-07-10)

## Spack Bugfixes

- Spec removed from an environment where not actually removed if `--force` was not given (#37877)
- Speed-up module file generation (#37739)
- Hotfix for a few recipes that treat CMake as a link dependency (#35816)
- Fix re-running stand-alone test a second time, which was getting a trailing spurious failure (#37840)
- Fixed reading JSON manifest on Cray, reporting non-concrete specs (#37909)
- Fixed a few bugs when generating Dockerfiles from Spack (#37766,#37769)
- Fixed a few long-standing bugs when generating module files (#36678,#38347,#38465,#38455)
- Fixed issues with building Python extensions using an external Python (#38186)
- Fixed compiler removal from command line (#38057)
- Show external status as [e] (#33792)
- Backported `archspec` fixes (#37793)
- Improved a few error messages (#37791)


# v0.20.0 (2023-05-21)

`v0.20.0` is a major feature release.

## Features in this release

1. **`requires()` directive and enhanced package requirements**

   We've added some more enhancements to requirements in Spack (#36286).

   There is a new `requires()` directive for packages. `requires()` is the opposite of
   `conflicts()`. You can use it to impose constraints on this package when certain
   conditions are met:

   ```python
   requires(
       "%apple-clang",
       when="platform=darwin",
       msg="This package builds only with clang on macOS"
   )
   ```

   More on this in [the docs](
     https://spack.rtfd.io/en/latest/packaging_guide.html#conflicts-and-requirements).

   You can also now add a `when:` clause to `requires:` in your `packages.yaml`
   configuration or in an environment:

   ```yaml
   packages:
     openmpi:
       require:
       - any_of: ["%gcc"]
         when: "@:4.1.4"
         message: "Only OpenMPI 4.1.5 and up can build with fancy compilers"
   ```

   More details can be found [here](
     https://spack.readthedocs.io/en/latest/build_settings.html#package-requirements)

2. **Exact versions**

   Spack did not previously have a way to distinguish a version if it was a prefix of
   some other version. For example, `@3.2` would match `3.2`, `3.2.1`, `3.2.2`, etc. You
   can now match *exactly* `3.2` with `@=3.2`. This is useful, for example, if you need
   to patch *only* the `3.2` version of a package. The new syntax is described in [the docs](
     https://spack.readthedocs.io/en/latest/basic_usage.html#version-specifier).

   Generally, when writing packages, you should prefer to use ranges like `@3.2` over
   the specific versions, as this allows the concretizer more leeway when selecting
   versions of dependencies. More details and recommendations are in the [packaging guide](
     https://spack.readthedocs.io/en/latest/packaging_guide.html#ranges-versus-specific-versions).

   See #36273 for full details on the version refactor.

3. **New testing interface**

   Writing package tests is now much simpler with a new [test interface](
     https://spack.readthedocs.io/en/latest/packaging_guide.html#stand-alone-tests).

   Writing a test is now as easy as adding a method that starts with `test_`:

   ```python
   class MyPackage(Package):
       ...

       def test_always_fails(self):
           """use assert to always fail"""
           assert False

       def test_example(self):
           """run installed example"""
           example = which(self.prefix.bin.example)
           example()
    ```

    You can use Python's native `assert` statement to implement your checks -- no more
    need to fiddle with `run_test` or other test framework methods. Spack will
    introspect the class and run `test_*` methods when you run `spack test`,

4. **More stable concretization**

   * Now, `spack concretize` will *only* concretize the new portions of the environment
     and will not change existing parts of an environment unless you specify `--force`.
     This has always been true for `unify:false`, but not for `unify:true` and
     `unify:when_possible` environments. Now it is true for all of them (#37438, #37681).

   * The concretizer has a new `--reuse-deps` argument that *only* reuses dependencies.
     That is, it will always treat the *roots* of your environment as it would with
     `--fresh`. This allows you to upgrade just the roots of your environment while
     keeping everything else stable (#30990).

5. **Weekly develop snapshot releases**

   Since last year, we have maintained a buildcache of `develop` at
   https://binaries.spack.io/develop, but the cache can grow to contain so many builds
   as to be unwieldy. When we get a stable `develop` build, we snapshot the release and
   add a corresponding tag the Spack repository. So, you can use a stack from a specific
   day. There are now tags in the spack repository like:

   * `develop-2023-05-14`
   * `develop-2023-05-18`

   that correspond to build caches like:

   * https://binaries.spack.io/develop-2023-05-14/e4s
   * https://binaries.spack.io/develop-2023-05-18/e4s

   We plan to store these snapshot releases weekly.

6. **Specs in buildcaches can be referenced by hash.**

   * Previously, you could run `spack buildcache list` and see the hashes in
     buildcaches, but referring to them by hash would fail.
   * You can now run commands like `spack spec` and `spack install` and refer to
     buildcache hashes directly, e.g. `spack install /abc123` (#35042)

7. **New package and buildcache index websites**

   Our public websites for searching packages have been completely revamped and updated.
   You can check them out here:

   * *Package Index*: https://packages.spack.io
   * *Buildcache Index*: https://cache.spack.io

   Both are searchable and more interactive than before. Currently major releases are
   shown; UI for browsing `develop` snapshots is coming soon.

8. **Default CMake and Meson build types are now Release**

   Spack has historically defaulted to building with optimization and debugging, but
   packages like `llvm` can be enormous with debug turned on. Our default build type for
   all Spack packages is now `Release` (#36679, #37436). This has a number of benefits:

   * much smaller binaries;
   * higher default optimization level; and
   * defining `NDEBUG` disables assertions, which may lead to further speedups.

   You can still get the old behavior back through requirements and package preferences.

## Other new commands and directives

* `spack checksum` can automatically add new versions to package (#24532)
* new command: `spack pkg grep` to easily search package files (#34388)
* New `maintainers` directive (#35083)
* Add `spack buildcache push` (alias to `buildcache create`) (#34861)
* Allow using `-j` to control the parallelism of concretization (#37608)
* Add `--exclude` option to 'spack external find' (#35013)

## Other new features of note

* editing: add higher-precedence `SPACK_EDITOR` environment variable
* Many YAML formatting improvements from updating `ruamel.yaml` to the latest version
  supporting Python 3.6. (#31091, #24885, #37008).
* Requirements and preferences should not define (non-git) versions (#37687, #37747)
* Environments now store spack version/commit in `spack.lock` (#32801)
* User can specify the name of the `packages` subdirectory in repositories (#36643)
* Add container images supporting RHEL alternatives (#36713)
* make version(...) kwargs explicit (#36998)

## Notable refactors

* buildcache create: reproducible tarballs (#35623)
* Bootstrap most of Spack dependencies using environments (#34029)
* Split `satisfies(..., strict=True/False)` into two functions (#35681)
* spack install: simplify behavior when inside environments (#35206)

## Binary cache and stack updates

* Major simplification of CI boilerplate in stacks (#34272, #36045)
* Many improvements to our CI pipeline's reliability

## Removals, Deprecations, and disablements
* Module file generation is disabled by default; you'll need to enable it to use it (#37258)
* Support for Python 2 was deprecated in `v0.19.0` and has been removed. `v0.20.0` only
  supports Python 3.6 and higher.
* Deprecated target names are no longer recognized by Spack. Use generic names instead:
  * `graviton` is now `cortex_a72`
  * `graviton2` is now `neoverse_n1`
  * `graviton3` is now `neoverse_v1`
* `blacklist` and `whitelist` in module configuration were deprecated in `v0.19.0` and are
  removed in this release. Use `exclude` and `include` instead.
* The `ignore=` parameter of the `extends()` directive has been removed. It was not used by
  any builtin packages and is no longer needed to avoid conflicts in environment views (#35588).
* Support for the old YAML buildcache format has been removed. It was deprecated in `v0.19.0` (#34347).
* `spack find --bootstrap` has been removed. It was deprecated in `v0.19.0`. Use `spack
  --bootstrap find` instead (#33964).
* `spack bootstrap trust` and `spack bootstrap untrust` are now removed, having been
  deprecated in `v0.19.0`. Use `spack bootstrap enable` and `spack bootstrap disable`.
* The `--mirror-name`, `--mirror-url`, and `--directory` options to buildcache and
  mirror commands were deprecated in `v0.19.0` and have now been removed. They have been
  replaced by positional arguments (#37457).
* Deprecate `env:` as top level environment key (#37424)
* deprecate buildcache create --rel, buildcache install --allow-root (#37285)
* Support for very old perl-like spec format strings (e.g., `$_$@$%@+$+$=`) has been
  removed (#37425). This was deprecated in in `v0.15` (#10556).

## Notable Bugfixes

* bugfix: don't fetch package metadata for unknown concrete specs (#36990)
* Improve package source code context display on error  (#37655)
* Relax environment manifest filename requirements and lockfile identification criteria (#37413)
* `installer.py`: drop build edges of installed packages by default (#36707)
* Bugfix: package requirements with git commits (#35057, #36347)
* Package requirements: allow single specs in requirement lists (#36258)
* conditional variant values: allow boolean (#33939)
* spack uninstall: follow run/link edges on --dependents (#34058)

## Spack community stats

* 7,179 total packages, 499 new since `v0.19.0`
    * 329 new Python packages
    * 31 new R packages
* 336 people contributed to this release
    * 317 committers to packages
    * 62 committers to core


# v0.19.1 (2023-02-07)

### Spack Bugfixes

* `buildcache create`: make "file exists" less verbose (#35019)
* `spack mirror create`: don't change paths to urls (#34992)
* Improve error message for requirements (#33988)
* uninstall: fix accidental cubic complexity (#34005)
* scons: fix signature for `install_args` (#34481)
* Fix `combine_phase_logs` text encoding issues (#34657)
* Use a module-like object to propagate changes in the MRO, when setting build env (#34059)
* PackageBase should not define builder legacy attributes (#33942)
* Forward lookup of the "run_tests" attribute (#34531)
* Bugfix for timers (#33917, #33900)
* Fix path handling in prefix inspections (#35318)
* Fix libtool filter for Fujitsu compilers (#34916)
* Bug fix for duplicate rpath errors on macOS when creating build caches (#34375)
* FileCache: delete the new cache file on exception (#34623)
* Propagate exceptions from Spack python console (#34547)
* Tests: Fix a bug/typo in a `config_values.py` fixture (#33886)
* Various CI fixes (#33953, #34560, #34560, #34828)
* Docs: remove monitors and analyzers, typos (#34358, #33926)
* bump release version for tutorial command (#33859)


# v0.19.0 (2022-11-11)

`v0.19.0` is a major feature release.

## Major features in this release

1. **Package requirements**

   Spack's traditional [package preferences](
     https://spack.readthedocs.io/en/latest/build_settings.html#package-preferences)
   are soft, but we've added hard requirements to `packages.yaml` and `spack.yaml`
   (#32528, #32369). Package requirements use the same syntax as specs:

   ```yaml
   packages:
     libfabric:
       require: "@1.13.2"
     mpich:
       require:
       - one_of: ["+cuda", "+rocm"]
   ```

   More details in [the docs](
     https://spack.readthedocs.io/en/latest/build_settings.html#package-requirements).

2. **Environment UI Improvements**

   * Fewer surprising modifications to `spack.yaml` (#33711):

     * `spack install` in an environment will no longer add to the `specs:` list; you'll
       need to either use `spack add <spec>` or `spack install --add <spec>`.

     * Similarly, `spack uninstall` will not remove from your environment's `specs:`
       list; you'll need to use `spack remove` or `spack uninstall --remove`.

     This will make it easier to manage an environment, as there is clear separation
     between the stack to be installed (`spack.yaml`/`spack.lock`) and which parts of
     it should be installed (`spack install` / `spack uninstall`).

   * `concretizer:unify:true` is now the default mode for new environments (#31787)

     We see more users creating `unify:true` environments now. Users who need
     `unify:false` can add it to their environment to get the old behavior. This will
     concretize every spec in the environment independently.

   * Include environment configuration from URLs (#29026, [docs](
       https://spack.readthedocs.io/en/latest/environments.html#included-configurations))

     You can now include configuration in your environment directly from a URL:

     ```yaml
     spack:
       include:
       - https://github.com/path/to/raw/config/compilers.yaml
     ```

4. **Multiple Build Systems**

   An increasing number of packages in the ecosystem need the ability to support
   multiple build systems (#30738, [docs](
     https://spack.readthedocs.io/en/latest/packaging_guide.html#multiple-build-systems)),
   either across versions, across platforms, or within the same version of the software.
   This has been hard to support through multiple inheritance, as methods from different
   build system superclasses would conflict. `package.py` files can now define separate
   builder classes with installation logic for different build systems, e.g.:

   ```python
   class ArpackNg(CMakePackage, AutotoolsPackage):

       build_system(
           conditional("cmake", when="@0.64:"),
           conditional("autotools", when="@:0.63"),
           default="cmake",
       )

   class CMakeBuilder(spack.build_systems.cmake.CMakeBuilder):
       def cmake_args(self):
           pass

   class Autotoolsbuilder(spack.build_systems.autotools.AutotoolsBuilder):
       def configure_args(self):
           pass
   ```

5. **Compiler and variant propagation**

   Currently, compiler flags and variants are inconsistent: compiler flags set for a
   package are inherited by its dependencies, while variants are not. We should have
   these be consistent by allowing for inheritance to be enabled or disabled for both
   variants and compiler flags.

   Example syntax:
   - `package ++variant`:
         enabled variant that will be propagated to dependencies
   - `package +variant`:
         enabled variant that will NOT be propagated to dependencies
   - `package ~~variant`:
         disabled variant that will be propagated to dependencies
   - `package ~variant`:
         disabled variant that will NOT be propagated to dependencies
   - `package cflags==-g`:
         `cflags` will be propagated to dependencies
   - `package cflags=-g`:
         `cflags` will NOT be propagated to dependencies

   Syntax for non-boolean variants is similar to compiler flags. More in the docs for
   [variants](
     https://spack.readthedocs.io/en/latest/basic_usage.html#variants) and [compiler flags](
     https://spack.readthedocs.io/en/latest/basic_usage.html#compiler-flags).

6. **Enhancements to git version specifiers**

   * `v0.18.0` added the ability to use git commits as versions. You can now use the
     `git.` prefix to specify git tags or branches as versions. All of these are valid git
     versions in `v0.19` (#31200):

     ```console
     foo@abcdef1234abcdef1234abcdef1234abcdef1234      # raw commit
     foo@git.abcdef1234abcdef1234abcdef1234abcdef1234  # commit with git prefix
     foo@git.develop                                   # the develop branch
     foo@git.0.19                                      # use the 0.19 tag
     ```

   * `v0.19` also gives you more control over how Spack interprets git versions, in case
     Spack cannot detect the version from the git repository. You can suffix a git
     version with `=<version>` to force Spack to concretize it as a particular version
     (#30998, #31914, #32257):

     ```console
     # use mybranch, but treat it as version 3.2 for version comparison
     foo@git.mybranch=3.2

     # use the given commit, but treat it as develop for version comparison
     foo@git.abcdef1234abcdef1234abcdef1234abcdef1234=develop
     ```

     More in [the docs](
       https://spack.readthedocs.io/en/latest/basic_usage.html#version-specifier)

7. **Changes to Cray EX Support**

   Cray machines have historically had their own "platform" within Spack, because we
   needed to go through the module system to leverage compilers and MPI installations on
   these machines. The Cray EX programming environment now provides standalone `craycc`
   executables and proper `mpicc` wrappers, so Spack can treat EX machines like Linux
   with extra packages (#29392).

   We expect this to greatly reduce bugs, as external packages and compilers can now be
   used by prefix instead of through modules. We will also no longer be subject to
   reproducibility issues when modules change from Cray PE release to release and from
   site to site. This also simplifies dealing with the underlying Linux OS on cray
   systems, as Spack will properly model the machine's OS as either SuSE or RHEL.

8. **Improvements to tests and testing in CI**

   * `spack ci generate --tests` will generate a `.gitlab-ci.yml` file that not only does
     builds but also runs tests for built packages (#27877). Public GitHub pipelines now
     also run tests in CI.

   * `spack test run --explicit` will only run tests for packages that are explicitly
     installed, instead of all packages.

9. **Experimental binding link model**

   You can add a new option to `config.yaml` to make Spack embed absolute paths to
   needed shared libraries in ELF executables and shared libraries on Linux (#31948, [docs](
     https://spack.readthedocs.io/en/latest/config_yaml.html#shared-linking-bind)):

   ```yaml
   config:
     shared_linking:
       type: rpath
       bind: true
   ```

   This can improve launch time at scale for parallel applications, and it can make
   installations less susceptible to environment variables like `LD_LIBRARY_PATH`, even
   especially when dealing with external libraries that use `RUNPATH`. You can think of
   this as a faster, even higher-precedence version of `RPATH`.

## Other new features of note

* `spack spec` prints dependencies more legibly. Dependencies in the output now appear
  at the *earliest* level of indentation possible (#33406)
* You can override `package.py` attributes like `url`, directly in `packages.yaml`
  (#33275, [docs](
    https://spack.readthedocs.io/en/latest/build_settings.html#assigning-package-attributes))
* There are a number of new architecture-related format strings you can use in Spack
  configuration files to specify paths (#29810, [docs](
    https://spack.readthedocs.io/en/latest/configuration.html#config-file-variables))
* Spack now supports bootstrapping Clingo on Windows (#33400)
* There is now support for an `RPATH`-like library model on Windows (#31930)

## Performance Improvements

* Major performance improvements for installation from binary caches (#27610, #33628,
  #33636, #33608, #33590, #33496)
* Test suite can now be parallelized using `xdist` (used in GitHub Actions) (#32361)
* Reduce lock contention for parallel builds in environments (#31643)

## New binary caches and stacks

* We now build nearly all of E4S with `oneapi` in our buildcache (#31781, #31804,
  #31804, #31803, #31840, #31991, #32117, #32107, #32239)
* Added 3 new machine learning-centric stacks to binary cache: `x86_64_v3`, CUDA, ROCm
  (#31592, #33463)

## Removals and Deprecations

* Support for Python 3.5 is dropped (#31908). Only Python 2.7 and 3.6+ are officially
  supported.

* This is the last Spack release that will support Python 2 (#32615). Spack `v0.19`
  will emit a deprecation warning if you run it with Python 2, and Python 2 support will
  soon be removed from the `develop` branch.

* `LD_LIBRARY_PATH` is no longer set by default by `spack load` or module loads.

  Setting `LD_LIBRARY_PATH` in Spack environments/modules can cause binaries from
  outside of Spack to crash, and Spack's own builds use `RPATH` and do not need
  `LD_LIBRARY_PATH` set in order to run. If you still want the old behavior, you
  can run these commands to configure Spack to set `LD_LIBRARY_PATH`:

  ```console
  spack config add modules:prefix_inspections:lib64:[LD_LIBRARY_PATH]
  spack config add modules:prefix_inspections:lib:[LD_LIBRARY_PATH]
  ```

* The `spack:concretization:[together|separately]` has been removed after being
  deprecated in `v0.18`. Use `concretizer:unify:[true|false]`.
* `config:module_roots` is no longer supported after being deprecated in `v0.18`. Use
  configuration in module sets instead (#28659, [docs](
    https://spack.readthedocs.io/en/latest/module_file_support.html)).
* `spack activate` and `spack deactivate` are no longer supported, having been
  deprecated in `v0.18`. Use an environment with a view instead of
  activating/deactivating ([docs](
    https://spack.readthedocs.io/en/latest/environments.html#configuration-in-spack-yaml)).
* The old YAML format for buildcaches is now deprecated (#33707). If you are using an
  old buildcache with YAML metadata you will need to regenerate it with JSON metadata.
* `spack bootstrap trust` and `spack bootstrap untrust` are deprecated in favor of
  `spack bootstrap enable` and `spack bootstrap disable` and will be removed in `v0.20`.
  (#33600)
* The `graviton2` architecture has been renamed to `neoverse_n1`, and `graviton3`
  is now `neoverse_v1`. Buildcaches using the old architecture names will need to be rebuilt.
* The terms `blacklist` and `whitelist` have been replaced with `include` and `exclude`
  in all configuration files (#31569). You can use `spack config update` to
  automatically fix your configuration files.

## Notable Bugfixes

* Permission setting on installation now handles effective uid properly (#19980)
* `buildable:true` for an MPI implementation now overrides `buildable:false` for `mpi` (#18269)
* Improved error messages when attempting to use an unconfigured compiler (#32084)
* Do not punish explicitly requested compiler mismatches in the solver (#30074)
* `spack stage`: add missing --fresh and --reuse (#31626)
* Fixes for adding build system executables like `cmake` to package scope (#31739)
* Bugfix for binary relocation with aliased strings produced by newer `binutils` (#32253)

## Spack community stats

* 6,751 total packages, 335 new since `v0.18.0`
    * 141 new Python packages
    * 89 new R packages
* 303 people contributed to this release
    * 287 committers to packages
    * 57 committers to core


# v0.18.1 (2022-07-19)

### Spack Bugfixes
* Fix several bugs related to bootstrapping (#30834,#31042,#31180)
* Fix a regression that was causing spec hashes to differ between
  Python 2 and Python 3 (#31092)
* Fixed compiler flags for oneAPI and DPC++ (#30856)
* Fixed several issues related to concretization (#31142,#31153,#31170,#31226)
* Improved support for Cray manifest file and `spack external find` (#31144,#31201,#31173,#31186)
* Assign a version to openSUSE Tumbleweed according to the GLIBC version
  in the system (#19895)
* Improved Dockerfile generation for `spack containerize` (#29741,#31321)
* Fixed a few bugs related to concurrent execution of commands (#31509,#31493,#31477)

### Package updates
* WarpX: add v22.06, fixed libs property (#30866,#31102)
* openPMD: add v0.14.5, update recipe for @develop (#29484,#31023)

# v0.18.0 (2022-05-28)

`v0.18.0` is a major feature release.

## Major features in this release

1. **Concretizer now reuses by default**

   `spack install --reuse` was introduced in `v0.17.0`, and `--reuse`
   is now the default concretization mode. Spack will try hard to
   resolve dependencies using installed packages or binaries (#30396).

   To avoid reuse and to use the latest package configurations, (the
   old default), you can use `spack install --fresh`, or add
   configuration like this to your environment or `concretizer.yaml`:

   ```yaml
   concretizer:
       reuse: false
   ```

2. **Finer-grained hashes**

   Spack hashes now include `link`, `run`, *and* `build` dependencies,
   as well as a canonical hash of package recipes. Previously, hashes
   only included `link` and `run` dependencies (though `build`
   dependencies were stored by environments). We coarsened the hash to
   reduce churn in user installations, but the new default concretizer
   behavior mitigates this concern and gets us reuse *and* provenance.
   You will be able to see the build dependencies of new installations
   with `spack find`. Old installations will not change and their
   hashes will not be affected. (#28156, #28504, #30717, #30861)

3. **Improved error messages**

   Error handling with the new concretizer is now done with
   optimization criteria rather than with unsatisfiable cores, and
   Spack reports many more details about conflicting constraints.
   (#30669)

4. **Unify environments when possible**

   Environments have thus far supported `concretization: together` or
   `concretization: separately`. These have been replaced by a new
   preference in `concretizer.yaml`:

   ```yaml
   concretizer:
       unify: [true|false|when_possible]
   ```

   `concretizer:unify:when_possible` will *try* to resolve a fully
   unified environment, but if it cannot, it will create multiple
   configurations of some packages where it has to. For large
   environments that previously had to be concretized separately, this
   can result in a huge speedup (40-50x). (#28941)

5. **Automatically find externals on Cray machines**

   Spack can now automatically discover installed packages in the Cray
   Programming Environment by running `spack external find` (or `spack
   external read-cray-manifest` to *only* query the PE). Packages from
   the PE (e.g., `cray-mpich` are added to the database with full
   dependency information, and compilers from the PE are added to
   `compilers.yaml`. Available with the June 2022 release of the Cray
   Programming Environment. (#24894, #30428)

6. **New binary format and hardened signing**

   Spack now has an updated binary format, with improvements for
   security. The new format has a detached signature file, and Spack
   verifies the signature before untarring or decompressing the binary
   package. The previous format embedded the signature in a `tar`
   file, which required the client to run `tar` *before* verifying
   (#30750). Spack can still install from build caches using the old
   format, but we encourage users to switch to the new format going
   forward.

   Production GitLab pipelines have been hardened to securely sign
   binaries. There is now a separate signing stage so that signing
   keys are never exposed to build system code, and signing keys are
   ephemeral and only live as long as the signing pipeline stage.
   (#30753)

7. **Bootstrap mirror generation**

   The `spack bootstrap mirror` command can automatically create a
   mirror for bootstrapping the concretizer and other needed
   dependencies in an air-gapped environment. (#28556)

8. **Nascent Windows support**

   Spack now has initial support for Windows. Spack core has been
   refactored to run in the Windows environment, and a small number of
   packages can now build for Windows. More details are
   [in the documentation](https://spack.rtfd.io/en/latest/getting_started.html#spack-on-windows)
   (#27021, #28385, many more)

9. **Makefile generation**

   `spack env depfile` can be used to generate a `Makefile` from an
   environment, which can be used to build packages the environment
   in parallel on a single node. e.g.:

   ```console
   spack -e myenv env depfile > Makefile
   make
   ```

   Spack propagates `gmake` jobserver information to builds so that
   their jobs can share cores. (#30039, #30254, #30302, #30526)

10. **New variant features**

    In addition to being conditional themselves, variants can now have
    [conditional *values*](https://spack.readthedocs.io/en/latest/packaging_guide.html#conditional-possible-values)
    that are only possible for certain configurations of a package. (#29530)

    Variants can be
    [declared "sticky"](https://spack.readthedocs.io/en/latest/packaging_guide.html#sticky-variants),
    which prevents them from being enabled or disabled by the
    concretizer. Sticky variants must be set explicitly by users
    on the command line or in `packages.yaml`. (#28630)

* Allow conditional possible values in variants
* Add a "sticky" property to variants


## Other new features of note

* Environment views can optionally link only `run` dependencies
  with `link:run` (#29336)
* `spack external find --all` finds library-only packages in
  addition to build dependencies (#28005)
* Customizable `config:license_dir` option (#30135)
* `spack external find --path PATH` takes a custom search path (#30479)
* `spack spec` has a new `--format` argument like `spack find` (#27908)
* `spack concretize --quiet` skips printing concretized specs (#30272)
* `spack info` now has cleaner output and displays test info (#22097)
* Package-level submodule option for git commit versions (#30085, #30037)
* Using `/hash` syntax to refer to concrete specs in an environment
  now works even if `/hash` is not installed. (#30276)

## Major internal refactors

* full hash (see above)
* new develop versioning scheme `0.19.0-dev0`
* Allow for multiple dependencies/dependents from the same package (#28673)
* Splice differing virtual packages (#27919)

## Performance Improvements

* Concretization of large environments with `unify: when_possible` is
  much faster than concretizing separately (#28941, see above)
* Single-pass view generation algorithm is 2.6x faster (#29443)

## Archspec improvements

* `oneapi` and `dpcpp` flag support (#30783)
* better support for `M1` and `a64fx` (#30683)

## Removals and Deprecations

* Spack no longer supports Python `2.6` (#27256)
* Removed deprecated `--run-tests` option of `spack install`;
  use `spack test` (#30461)
* Removed deprecated `spack flake8`; use `spack style` (#27290)

* Deprecate `spack:concretization` config option; use
  `concretizer:unify` (#30038)
* Deprecate top-level module configuration; use module sets (#28659)
* `spack activate` and `spack deactivate` are deprecated in favor of
  environments; will be removed in `0.19.0` (#29430; see also `link:run`
  in #29336 above)

## Notable Bugfixes

* Fix bug that broke locks with many parallel builds (#27846)
* Many bugfixes and consistency improvements for the new concretizer
  and `--reuse` (#30357, #30092, #29835, #29933, #28605, #29694, #28848)

## Packages

* `CMakePackage` uses `CMAKE_INSTALL_RPATH_USE_LINK_PATH` (#29703)
* Refactored `lua` support: `lua-lang` virtual supports both
  `lua` and `luajit` via new `LuaPackage` build system(#28854)
* PythonPackage: now installs packages with `pip` (#27798)
* Python: improve site_packages_dir handling (#28346)
* Extends: support spec, not just package name (#27754)
* `find_libraries`: search for both .so and .dylib on macOS (#28924)
* Use stable URLs and `?full_index=1` for all github patches (#29239)

## Spack community stats

* 6,416 total packages, 458 new since `v0.17.0`
    * 219 new Python packages
    * 60 new R packages
* 377 people contributed to this release
    * 337 committers to packages
    * 85 committers to core

# v0.17.3 (2022-07-14)

### Spack bugfixes

* Fix missing chgrp on symlinks in package installations (#30743)
* Allow having non-existing upstreams (#30744, #30746)
* Fix `spack stage` with custom paths (#30448)
* Fix failing call for `spack buildcache save-specfile` (#30637)
* Fix globbing in compiler wrapper (#30699)

# v0.17.2 (2022-04-13)

### Spack bugfixes
* Fix --reuse with upstreams set in an environment (#29680)
* config add: fix parsing of validator error to infer type from oneOf (#29475)
* Fix spack -C command_line_scope used in conjunction with other flags (#28418)
* Use Spec.constrain to construct spec lists for stacks (#28783)
* Fix bug occurring when searching for inherited patches in packages (#29574)
* Fixed a few bugs when manipulating symlinks (#28318, #29515, #29636)
* Fixed a few minor bugs affecting command prompt, terminal title and argument completion (#28279, #28278, #28939, #29405, #29070, #29402)
* Fixed a few bugs affecting the spack ci command (#29518, #29419)
* Fix handling of Intel compiler environment (#29439)
* Fix a few edge cases when reindexing the DB (#28764)
* Remove "Known issues" from documentation (#29664)
* Other miscellaneous bugfixes (0b72e070583fc5bcd016f5adc8a84c99f2b7805f, #28403, #29261)

# v0.17.1 (2021-12-23)

### Spack Bugfixes
* Allow locks to work under high contention (#27846)
* Improve errors messages from clingo (#27707 #27970)
* Respect package permissions for sbang (#25764)
* Fix --enable-locks behavior (#24675)
* Fix log-format reporter ignoring install errors (#25961)
* Fix overloaded argparse keys (#27379)
* Allow style commands to run with targets other than "develop" (#27472)
* Log lock messages to debug level, instead of verbose level (#27408)
* Handle invalid unicode while logging (#21447)
* spack audit: fix API calls to variants (#27713)
* Provide meaningful message for empty environment installs (#28031)
* Added opensuse leap containers to spack containerize (#27837)
* Revert "patches: make re-applied patches idempotent" (#27625)
* MANPATH can use system defaults (#21682)
* Add "setdefault" subcommand to `spack module tcl` (#14686)
* Regenerate views when specs already installed (#28113)

### Package bugfixes
* Fix external package detection for OpenMPI (#27255)
* Update the UPC++ package to 2021.9.0 (#26996)
* Added py-vermin v1.3.2 (#28072)

# v0.17.0 (2021-11-05)

`v0.17.0` is a major feature release.

## Major features in this release

1. **New concretizer is now default**
   The new concretizer introduced as an experimental feature in `v0.16.0`
   is now the default (#25502). The new concretizer is based on the
   [clingo](https://github.com/potassco/clingo) logic programming system,
   and it enables us to do much higher quality and faster dependency solving
   The old concretizer is still available via the `concretizer: original`
   setting, but it is deprecated and will be removed in `v0.18.0`.

2. **Binary Bootstrapping**
   To make it easier to use the new concretizer and binary packages,
   Spack now bootstraps `clingo` and `GnuPG` from public binaries. If it
   is not able to bootstrap them from binaries, it installs them from
   source code. With these changes, you should still be able to clone Spack
   and start using it almost immediately. (#21446, #22354, #22489, #22606,
   #22720, #22720, #23677, #23946, #24003, #25138, #25607, #25964, #26029,
   #26399, #26599).

3. **Reuse existing packages (experimental)**
   The most wanted feature from our
   [2020 user survey](https://spack.io/spack-user-survey-2020/) and
   the most wanted Spack feature of all time (#25310). `spack install`,
   `spack spec`, and `spack concretize` now have a `--reuse` option, which
   causes Spack to minimize the number of rebuilds it does. The `--reuse`
   option will try to find existing installations and binary packages locally
   and in registered mirrors, and will prefer to use them over building new
   versions. This will allow users to build from source *far* less than in
   prior versions of Spack. This feature will continue to be improved, with
   configuration options and better CLI expected in `v0.17.1`. It will become
   the *default* concretization mode in `v0.18.0`.

4. **Better error messages**
   We have improved the error messages generated by the new concretizer by
   using *unsatisfiable cores*. Spack will now print a summary of the types
   of constraints that were violated to make a spec unsatisfiable (#26719).

5. **Conditional variants**
   Variants can now have a `when="<spec>"` clause, allowing them to be
   conditional based on the version or other attributes of a package (#24858).

6. **Git commit versions**
   In an environment and on the command-line, you can now provide a full,
   40-character git commit as a version for any package with a top-level
   `git` URL.  e.g., `spack install hdf5@45bb27f58240a8da7ebb4efc821a1a964d7712a8`.
   Spack will compare the commit to tags in the git repository to understand
   what versions it is ahead of or behind.

7. **Override local config and cache directories**
   You can now set `SPACK_DISABLE_LOCAL_CONFIG` to disable the `~/.spack` and
   `/etc/spack` configuration scopes. `SPACK_USER_CACHE_PATH` allows you to
   move caches out of `~/.spack`, as well (#27022, #26735). This addresses
   common problems where users could not isolate CI environments from local
   configuration.

8. **Improvements to Spack Containerize**
   For added reproducibility, you can now pin the Spack version used by
   `spack containerize` (#21910). The container build will only build
   with the Spack version pinned at build recipe creation instead of the
   latest Spack version.

9. **New commands for dealing with tags**
   The `spack tags` command allows you to list tags on packages (#26136), and you
   can list tests and filter tags with `spack test list` (#26842).

## Other new features of note

* Copy and relocate environment views as stand-alone installations (#24832)
* `spack diff` command can diff two installed specs (#22283, #25169)
* `spack -c <config>` can set one-off config parameters on CLI (#22251)
* `spack load --list` is an alias for `spack find --loaded` (#27184)
* `spack gpg` can export private key with `--secret` (#22557)
* `spack style` automatically bootstraps dependencies (#24819)
* `spack style --fix` automatically invokes `isort` (#24071)
* build dependencies can be installed from build caches with `--include-build-deps` (#19955)
* `spack audit` command for checking package constraints (#23053)
* Spack can now fetch from `CVS` repositories (yep, really) (#23212)
* `spack monitor` lets you upload analysis about installations to a
  [spack monitor server](https://github.com/spack/spack-monitor) (#23804, #24321,
  #23777, #25928))
* `spack python --path` shows which `python` Spack is using (#22006)
* `spack env activate --temp` can create temporary environments (#25388)
* `--preferred` and `--latest` options for `spack checksum` (#25830)
* `cc` is now pure posix and runs on Alpine (#26259)
* `SPACK_PYTHON` environment variable sets which `python` spack uses (#21222)
* `SPACK_SKIP_MODULES` lets you source `setup-env.sh` faster if you don't need modules (#24545)

## Major internal refactors

* `spec.yaml` files are now `spec.json`, yielding a large speed improvement (#22845)
* Splicing allows Spack specs to store mixed build provenance (#20262)
* More extensive hooks API for installations (#21930)
* New internal API for getting the active environment (#25439)

## Performance Improvements

* Parallelize separate concretization in environments; Previously 55 min E4S solve
    now takes 2.5 min (#26264)
* Drastically improve YamlFilesystemView file removal performance via batching (#24355)
* Speed up spec comparison (#21618)
* Speed up environment activation (#25633)

## Archspec improvements
* support for new generic `x86_64_v2`, `x86_64_v3`, `x86_64_v4` targets
    (see [archspec#31](https://github.com/archspec/archspec-json/pull/31))
* `spack arch --generic` lets you get the best generic architecture for
    your node (#27061)
* added support for aocc (#20124), `arm` compiler on `graviton2` (#24904)
    and on `a64fx` (#24524),

## Infrastructure, buildcaches, and services

* Add support for GCS Bucket Mirrors (#26382)
* Add `spackbot` to help package maintainers with notifications. See
  [spack.github.io/spackbot](https://spack.github.io/spackbot/)
* Reproducible pipeline builds with `spack ci rebuild` (#22887)
* Removed redundant concretizations from GitLab pipeline generation (#26622)
* Spack CI no longer generates jobs for unbuilt specs (#20435)
* Every pull request pipeline has its own buildcache (#25529)
* `--no-add` installs only specified specs and only if already present in… (#22657)
* Add environment-aware `spack buildcache sync` command (#25470)
* Binary cache installation speedups and improvements (#19690, #20768)

## Deprecations and Removals

* `spack setup` was deprecated in v0.16.0, and has now been removed.
  Use `spack develop` and `spack dev-build`.
* Remove unused `--dependencies` flag from `spack load` (#25731)
* Remove stubs for `spack module [refresh|find|rm|loads]`, all of which
  were deprecated in 2018.

## Notable Bugfixes

* Deactivate previous env before activating new one (#25409)
* Many fixes to error codes from `spack install` (#21319, #27012, #25314)
* config add: infer type based on JSON schema validation errors (#27035)
* `spack config edit` now works even if `spack.yaml` is broken (#24689)

## Packages

* Allow non-empty version ranges like `1.1.0:1.1` (#26402)
* Remove `.99`'s from many version ranges (#26422)
* Python: use platform-specific site packages dir (#25998)
* `CachedCMakePackage` for using *.cmake initial config files (#19316)
* `lua-lang` allows swapping `lua` and `luajit` (#22492)
* Better support for `ld.gold` and `ld.lld` (#25626)
* build times are now stored as metadata in `$prefix/.spack` (#21179)
* post-install tests can be reused in smoke tests (#20298)
* Packages can use `pypi` attribute to infer `homepage`/`url`/`list_url` (#17587)
* Use gnuconfig package for `config.guess` file replacement (#26035)
* patches: make re-applied patches idempotent (#26784)

## Spack community stats

* 5969 total packages, 920 new since `v0.16.0`
    * 358 new Python packages, 175 new R packages
* 513 people contributed to this release
    * 490 committers to packages
    * 105 committers to core
* Lots of GPU updates:
    * ~77 CUDA-related commits
    * ~66 AMD-related updates
    * ~27 OneAPI-related commits
    * 30 commits from AMD toolchain support
* `spack test` usage in packages is increasing
    * 1669 packages with tests (mostly generic python tests)
    * 93 packages with their own tests


# v0.16.3 (2021-09-21)

* clang/llvm: fix version detection (#19978)
* Fix use of quotes in Python build system (#22279)
* Cray: fix extracting paths from module files (#23472)
* Use AWS CloudFront for source mirror (#23978)
* Ensure all roots of an installed environment are marked explicit in db (#24277)
* Fix fetching for Python 3.8 and 3.9 (#24686)
* locks: only open lockfiles once instead of for every lock held (#24794)
* Remove the EOL centos:6 docker image

# v0.16.2 (2021-05-22)

* Major performance improvement for `spack load` and other commands. (#23661)
* `spack fetch` is now environment-aware. (#19166)
* Numerous fixes for the new, `clingo`-based concretizer. (#23016, #23307,
  #23090, #22896, #22534, #20644, #20537, #21148)
* Support for automatically bootstrapping `clingo` from source. (#20652, #20657
  #21364, #21446, #21913, #22354, #22444, #22460, #22489, #22610, #22631)
* Python 3.10 support: `collections.abc` (#20441)
* Fix import issues by using `__import__` instead of Spack package importe.
  (#23288, #23290)
* Bugfixes and `--source-dir` argument for `spack location`. (#22755, #22348,
  #22321)
* Better support for externals in shared prefixes. (#22653)
* `spack build-env` now prefers specs defined in the active environment.
  (#21642)
* Remove erroneous warnings about quotes in `from_sourcing_files`. (#22767)
* Fix clearing cache of `InternalConfigScope`. (#22609)
* Bugfix for active when pkg is already active error. (#22587)
* Make `SingleFileScope` able to repopulate the cache after clearing it.
  (#22559)
* Channelflow: Fix the package. (#22483)
* More descriptive error message for bugs in `package.py` (#21811)
* Use package-supplied `autogen.sh`. (#20319)
* Respect `-k/verify-ssl-false` in `_existing_url` method. (#21864)


# v0.16.1 (2021-02-22)

This minor release includes a new feature and associated fixes:
* intel-oneapi support through new packages (#20411, #20686, #20693, #20717,
  #20732, #20808, #21377, #21448)

This release also contains bug fixes/enhancements for:
* HIP/ROCm support (#19715, #20095)
* concretization (#19988, #20020, #20082, #20086, #20099, #20102, #20128,
  #20182, #20193, #20194, #20196, #20203, #20247, #20259, #20307, #20362,
  #20383, #20423, #20473, #20506, #20507, #20604, #20638, #20649, #20677,
  #20680, #20790)
* environment install reporting fix (#20004)
* avoid import in ABI compatibility info (#20236)
* restore ability of dev-build to skip patches (#20351)
* spack find -d spec grouping (#20028)
* spack smoke test support (#19987, #20298)
* macOS fixes (#20038, #21662)
* abstract spec comparisons (#20341)
* continuous integration (#17563)
* performance improvements for binary relocation (#19690, #20768)
* additional sanity checks for variants in builtin packages (#20373)
* do not pollute auto-generated configuration files with empty lists or
  dicts (#20526)

plus assorted documentation (#20021, #20174) and package bug fixes/enhancements
(#19617, #19933, #19986, #20006, #20097, #20198, #20794, #20906, #21411).


# v0.16.0 (2020-11-18)

`v0.16.0` is a major feature release.

## Major features in this release

1. **New concretizer (experimental)** Our new backtracking concretizer is
   now in Spack as an experimental feature. You will need to install
   `clingo@master+python` and set `concretizer: clingo` in `config.yaml`
   to use it. The original concretizer is not exhaustive and is not
   guaranteed to find a solution if one exists. We encourage you to use
   the new concretizer and to report any bugs you find with it. We
   anticipate making the new concretizer the default and including all
   required dependencies for it in Spack `v0.17`. For more details, see
   #19501.

2. **spack test (experimental)** Users can add `test()` methods to their
   packages to run smoke tests on installations with the new `spack test`
   command (the old `spack test` is now `spack unit-test`). `spack test`
   is environment-aware, so you can `spack install` an environment and
   `spack test run` smoke tests on all of its packages. Historical test
   logs can be perused with `spack test results`. Generic smoke tests for
   MPI implementations, C, C++, and Fortran compilers as well as specific
   smoke tests for 18 packages. This is marked experimental because the
   test API (`self.run_test()`) is likely to be change, but we encourage
   users to upstream tests, and we will maintain and refactor any that
   are added to mainline packages (#15702).

3. **spack develop** New `spack develop` command allows you to develop
   several packages at once within a Spack environment. Running
   `spack develop foo@v1` and `spack develop bar@v2` will check
    out specific versions of `foo` and `bar` into subdirectories, which you
    can then build incrementally with `spack install ` (#15256).

4. **More parallelism** Spack previously installed the dependencies of a
   _single_ spec in parallel. Entire environments can now be installed in
   parallel, greatly accelerating builds of large environments. get
   parallelism from individual specs. Spack now parallelizes entire
   environment builds (#18131).

5. **Customizable base images for spack containerize**
    `spack containerize` previously only output a `Dockerfile` based
    on `ubuntu`. You may now specify any base image of your choosing (#15028).

6. **more external finding** `spack external find` was added in `v0.15`,
   but only `cmake` had support. `spack external find` can now find
   `bison`, `cuda`, `findutils`, `flex`, `git`, `lustre` `m4`, `mpich`,
   `mvapich2`, `ncurses`, `openmpi`, `perl`, `spectrum-mpi`, `tar`, and
   `texinfo` on your system and add them automatically to
   `packages.yaml`.

7. **Support aocc, nvhpc, and oneapi compilers** We are aggressively
   pursuing support for the newest vendor compilers, especially those for
   the U.S. exascale and pre-exascale systems. Compiler classes and
   auto-detection for `aocc`, `nvhpc`, `oneapi` are now in Spack (#19345,
   #19294, #19330).

## Additional new features of note

* New `spack mark` command can be used to designate packages as explicitly
  installed, so that `spack gc` will not garbage-collect them (#16662).
* `install_tree` can be customized with Spack's projection format (#18341)
* `sbang` now lives in the `install_tree` so that all users can access it (#11598)
* `csh` and `tcsh` users no longer need to set `SPACK_ROOT` before
  sourcing `setup-env.csh` (#18225)
* Spec syntax now supports `variant=*` syntax for finding any package
  that has a particular variant (#19381).
* Spack respects `SPACK_GNUPGHOME` variable for custom GPG directories (#17139)
* Spack now recognizes Graviton chips

## Major refactors

* Use spawn instead of fork on Python >= 3.8 on macOS (#18205)
* Use indexes for public build caches (#19101, #19117, #19132, #19141,  #19209)
* `sbang` is an external package now (https://github.com/spack/sbang, #19582)
* `archspec` is an external package now (https://github.com/archspec/archspec, #19600)

## Deprecations and Removals

* `spack bootstrap` was deprecated in v0.14.0, and has now been removed.
* `spack setup` is deprecated as of v0.16.0.
* What was `spack test` is now called `spack unit-test`. `spack test` is
  now the smoke testing feature in (2) above.

## Bugfixes

Some of the most notable bugfixes in this release include:

* Better warning messages for deprecated syntax in `packages.yaml` (#18013)
* `buildcache list --allarch` now works properly (#17827)
* Many fixes and tests for buildcaches and binary relcoation (#15687,
  *#17455, #17418, #17455, #15687, #18110)

## Package Improvements

Spack now has 5050 total packages, 720 of which were added since `v0.15`.

* ROCm packages (`hip`, `aomp`, more) added by AMD (#19957, #19832, others)
* Many improvements for ARM support
* `llvm-flang`, `flang`, and `f18` removed, as `llvm` has real `flang`
  support since Flang was merged to LLVM mainline
* Emerging support for `spack external find` and `spack test` in packages.

## Infrastructure

* Major infrastructure improvements to pipelines on `gitlab.spack.io`
* Support for testing PRs from forks (#19248) is being enabled for all
  forks to enable rolling, up-to-date binary builds on `develop`


# v0.15.4 (2020-08-12)

This release contains one feature addition:

* Users can set `SPACK_GNUPGHOME` to override Spack's GPG path (#17139)

Several bugfixes for CUDA, binary packaging, and `spack -V`:

* CUDA package's `.libs` method searches for `libcudart` instead of `libcuda` (#18000)
* Don't set `CUDAHOSTCXX` in environments that contain CUDA (#17826)
* `buildcache create`: `NoOverwriteException` is a warning, not an error (#17832)
* Fix `spack buildcache list --allarch` (#17884)
* `spack -V` works with `releases/latest` tag and shallow clones (#17884)

And fixes for GitHub Actions and tests to ensure that CI passes on the
release branch (#15687, #17279, #17328, #17377, #17732).

# v0.15.3 (2020-07-28)

This release contains the following bugfixes:

* Fix handling of relative view paths (#17721)
* Fixes for binary relocation (#17418, #17455)
* Fix redundant printing of error messages in build environment (#17709)

It also adds a support script for Spack tutorials:

* Add a tutorial setup script to share/spack (#17705, #17722)

# v0.15.2 (2020-07-23)

This minor release includes two new features:

* Spack install verbosity is decreased, and more debug levels are added (#17546)
* The $spack/share/spack/keys directory contains public keys that may be optionally trusted for public binary mirrors (#17684)

This release also includes several important fixes:

* MPICC and related variables are now cleand in the build environment (#17450)
* LLVM flang only builds CUDA offload components when +cuda (#17466)
* CI pipelines no longer upload user environments that can contain secrets to the internet (#17545)
* CI pipelines add bootstrapped compilers to the compiler config (#17536)
* `spack buildcache list` does not exit on first failure and lists later mirrors (#17565)
* Apple's "gcc" executable that is an apple-clang compiler does not generate a gcc compiler config (#17589)
* Mixed compiler toolchains are merged more naturally across different compiler suffixes (#17590)
* Cray Shasta platforms detect the OS properly (#17467)
* Additional more minor fixes.

# v0.15.1 (2020-07-10)

This minor release includes several important fixes:

* Fix shell support on Cray (#17386)
* Fix use of externals installed with other Spack instances (#16954)
* Fix gcc+binutils build (#9024)
* Fixes for usage of intel-mpi (#17378 and #17382)
* Fixes to Autotools config.guess detection (#17333 and #17356)
* Update `spack install` message to prompt user when an environment is not
  explicitly activated (#17454)

This release also adds a mirror for all sources that are
fetched in Spack (#17077). It is expected to be useful when the
official website for a Spack package is unavailable.

# v0.15.0 (2020-06-28)

`v0.15.0` is a major feature release.

## Major Features in this release

1. **Cray support** Spack will now work properly on Cray "Cluster"
systems (non XC systems) and after a `module purge` command on Cray
systems. See #12989

2. **Virtual package configuration** Virtual packages are allowed in
packages.yaml configuration. This allows users to specify a virtual
package as non-buildable without needing to specify for each
implementation. See #14934

3. **New config subcommands** This release adds `spack config add` and
`spack config remove` commands to add to and remove from yaml
configuration files from the CLI. See #13920

4. **Environment activation** Anonymous environments are **no longer**
automatically activated in the current working directory. To activate
an environment from a `spack.yaml` file in the current directory, use
the `spack env activate .` command. This removes a concern that users
were too easily polluting their anonymous environments with accidental
installations. See #17258

5. **Apple clang compiler** The clang compiler and the apple-clang
compiler are now separate compilers in Spack. This allows Spack to
improve support for the apple-clang compiler. See #17110

6. **Finding external packages** Spack packages can now support an API
for finding external installations. This allows the `spack external
find` command to automatically add installations of those packages to
the user's configuration. See #15158


## Additional new features of note

* support for using Spack with the fish shell (#9279)
* `spack load --first` option to load first match (instead of prompting user) (#15622)
* support the Cray cce compiler both new and classic versions (#17256, #12989)
* `spack dev-build` command:
  * supports stopping before a specified phase (#14699)
  * supports automatically launching a shell in the build environment (#14887)
* `spack install --fail-fast` allows builds to fail at the first error (rather than best-effort) (#15295)
* environments: SpecList references can be dereferenced as compiler or dependency constraints (#15245)
* `spack view` command: new support for a copy/relocate view type (#16480)
* ci pipelines: see documentation for several improvements
* `spack mirror -a` command now supports excluding packages (#14154)
* `spack buildcache create` is now environment-aware (#16580)
* module generation: more flexible format for specifying naming schemes (#16629)
* lmod module generation: packages can be configured as core specs for lmod hierarchy (#16517)

## Deprecations and Removals

The following commands were deprecated in v0.13.0, and have now been removed:

* `spack configure`
* `spack build`
* `spack diy`

The following commands were deprecated in v0.14.0, and will be removed in the next major release:

* `spack bootstrap`

## Bugfixes

Some of the most notable bugfixes in this release include:

* Spack environments can now contain the string `-h` (#15429)
* The `spack install` gracefully handles being backgrounded (#15723, #14682)
* Spack uses `-isystem` instead of `-I` in cases that the underlying build system does as well (#16077)
* Spack no longer prints any specs that cannot be safely copied into a Spack command (#16462)
* Incomplete Spack environments containing python no longer cause problems (#16473)
* Several improvements to binary package relocation

## Package Improvements

The Spack project is constantly engaged in routine maintenance,
bugfixes, and improvements for the package ecosystem. Of particular
note in this release are the following:

* Spack now contains 4339 packages. There are 430 newly supported packages in v0.15.0
* GCC now builds properly on ARM architectures (#17280)
* Python: patched to support compiling mixed C/C++ python modules through distutils (#16856)
* improvements to pytorch and py-tensorflow packages
* improvements to major MPI implementations: mvapich2, mpich, openmpi, and others

## Spack Project Management:

* Much of the Spack CI infrastructure has moved from Travis to GitHub Actions (#16610, #14220, #16345)
* All merges to the `develop` branch run E4S CI pipeline (#16338)
* New `spack debug report` command makes reporting bugs easier (#15834)

# v0.14.2 (2020-04-15)

This is a minor release on the `0.14` series. It includes performance
improvements and bug fixes:

* Improvements to how `spack install` handles foreground/background (#15723)
* Major performance improvements for reading the package DB (#14693, #15777)
* No longer check for the old `index.yaml` database file (#15298)
* Properly activate environments with '-h' in the name (#15429)
* External packages have correct `.prefix` in environments/views (#15475)
* Improvements to computing env modifications from sourcing files (#15791)
* Bugfix on Cray machines when getting `TERM` env variable (#15630)
* Avoid adding spurious `LMOD` env vars to Intel modules (#15778)
* Don't output [+] for mock installs run during tests (#15609)

# v0.14.1 (2020-03-20)

This is a bugfix release on top of `v0.14.0`.  Specific fixes include:

* several bugfixes for parallel installation (#15339, #15341, #15220, #15197)
* `spack load` now works with packages that have been renamed (#14348)
* bugfix for `suite-sparse` installation (#15326)
* deduplicate identical suffixes added to module names (#14920)
* fix issues with `configure_args` during module refresh (#11084)
* increased test coverage and test fixes (#15237, #15354, #15346)
* remove some unused code (#15431)

# v0.14.0 (2020-02-23)

`v0.14.0` is a major feature release, with 3 highlighted features:

1. **Distributed builds.** Multiple Spack instances will now coordinate
   properly with each other through locks. This works on a single node
   (where you've called `spack` several times) or across multiple nodes
   with a shared filesystem. For example, with SLURM, you could build
   `trilinos` and its dependencies on 2 24-core nodes, with 3 Spack
   instances per node and 8 build jobs per instance, with `srun -N 2 -n 6
   spack install -j 8 trilinos`. This requires a filesystem with locking
   enabled, but not MPI or any other library for parallelism.

2.  **Build pipelines.** You can also build in parallel through Gitlab
   CI. Simply create a Spack environment and push it to Gitlab to build
   on Gitlab runners. Pipeline support is now integrated into a single
   `spack ci` command, so setting it up is easier than ever.  See the
   [Pipelines section](https://spack.readthedocs.io/en/v0.14.0/pipelines.html)
   in the docs.

3. **Container builds.** The new `spack containerize` command allows you
   to create a Docker or Singularity recipe from any Spack environment.
   There are options to customize the build if you need them. See the
   [Container Images section](https://spack.readthedocs.io/en/latest/containers.html)
   in the docs.

In addition, there are several other new commands, many bugfixes and
improvements, and `spack load` no longer requires modules, so you can use
it the same way on your laptop or on your supercomputer.

Spack grew by over 300 packages since our last release in November 2019,
and the project grew to over 500 contributors.  Thanks to all of you for
making yet another great release possible. Detailed notes below.

## Major new core features
* Distributed builds: spack instances coordinate and build in parallel (#13100)
* New `spack ci` command to manage CI pipelines (#12854)
* Generate container recipes from environments: `spack containerize` (#14202)
* `spack load` now works without using modules (#14062, #14628)
* Garbage collect old/unused installations with `spack gc` (#13534)
* Configuration files all set environment modifications the same way (#14372,
  [docs](https://spack.readthedocs.io/en/v0.14.0/configuration.html#environment-modifications))
* `spack commands --format=bash` auto-generates completion (#14393, #14607)
* Packages can specify alternate fetch URLs in case one fails (#13881)

## Improvements
* Improved locking for concurrency with environments (#14676, #14621, #14692)
* `spack test` sends args to `pytest`, supports better listing (#14319)
* Better support for aarch64 and cascadelake microarch (#13825, #13780, #13820)
* Archspec is now a separate library (see https://github.com/archspec/archspec)
* Many improvements to the `spack buildcache` command (#14237, #14346,
  #14466, #14467, #14639, #14642, #14659, #14696, #14698, #14714, #14732,
  #14929, #15003, #15086, #15134)

## Selected Bugfixes
* Compilers now require an exact match on version (#8735, #14730, #14752)
* Bugfix for patches that specified specific versions (#13989)
* `spack find -p` now works in environments (#10019, #13972)
* Dependency queries work correctly in `spack find` (#14757)
* Bugfixes for locking upstream Spack instances chains (#13364)
* Fixes for PowerPC clang optimization flags (#14196)
* Fix for issue with compilers and specific microarchitectures (#13733, #14798)

## New commands and options
* `spack ci` (#12854)
* `spack containerize` (#14202)
* `spack gc` (#13534)
* `spack load` accepts `--only package`, `--only dependencies` (#14062, #14628)
* `spack commands --format=bash` (#14393)
* `spack commands --update-completion` (#14607)
* `spack install --with-cache` has new option: `--no-check-signature` (#11107)
* `spack test` now has `--list`, `--list-long`, and `--list-names` (#14319)
* `spack install --help-cdash` moves CDash help out of the main help (#13704)

## Deprecations
* `spack release-jobs` has been rolled into `spack ci`
* `spack bootstrap` will be removed in a future version, as it is no longer
  needed to set up modules (see `spack load` improvements above)

## Documentation
* New section on building container images with Spack (see
  [docs](https://spack.readthedocs.io/en/latest/containers.html))
* New section on using `spack ci` command to build pipelines (see
  [docs](https://spack.readthedocs.io/en/latest/pipelines.html))
* Document how to add conditional dependencies (#14694)
* Document how to use Spack to replace Homebrew/Conda (#13083, see
  [docs](https://spack.readthedocs.io/en/latest/workflows.html#using-spack-to-replace-homebrew-conda))

## Important package changes
* 3,908 total packages (345 added since 0.13.0)
* Added first cut at a TensorFlow package (#13112)
* We now build R without "recommended" packages, manage them w/Spack (#12015)
* Elpa and OpenBLAS now leverage microarchitecture support (#13655, #14380)
* Fix `octave` compiler wrapper usage (#14726)
* Enforce that packages in `builtin` aren't missing dependencies (#13949)


# v0.13.4 (2020-02-07)

This release contains several bugfixes:

* bugfixes for invoking python in various environments (#14349, #14496, #14569)
* brought tab completion up to date (#14392)
* bugfix for removing extensions from views in order (#12961)
* bugfix for nondeterministic hashing for specs with externals (#14390)

# v0.13.3 (2019-12-23)

This release contains more major performance improvements for Spack
environments, as well as bugfixes for mirrors and a `python` issue with
RHEL8.

* mirror bugfixes: symlinks, duplicate patches, and exception handling (#13789)
* don't try to fetch `BundlePackages` (#13908)
* avoid re-fetching patches already added to a mirror (#13908)
* avoid re-fetching already added patches (#13908)
* avoid re-fetching already added patches (#13908)
* allow repeated invocations of `spack mirror create` on the same dir (#13908)
* bugfix for RHEL8 when `python` is unavailable (#14252)
* improve concretization performance in environments (#14190)
* improve installation performance in environments (#14263)

# v0.13.2 (2019-12-04)

This release contains major performance improvements for Spack environments, as
well as some bugfixes and minor changes.

* allow missing modules if they are blacklisted (#13540)
* speed up environment activation (#13557)
* mirror path works for unknown versions (#13626)
* environments: don't try to modify run-env if a spec is not installed (#13589)
* use semicolons instead of newlines in module/python command (#13904)
* verify.py: os.path.exists exception handling (#13656)
* Document use of the maintainers field (#13479)
* bugfix with config caching (#13755)
* hwloc: added 'master' version pointing at the HEAD of the master branch (#13734)
* config option to allow gpg warning suppression (#13744)
* fix for relative symlinks when relocating binary packages (#13727)
* allow binary relocation of strings in relative binaries (#13724)

# v0.13.1 (2019-11-05)

This is a bugfix release on top of `v0.13.0`.  Specific fixes include:

* `spack find` now displays variants and other spec constraints
* bugfix: uninstall should find concrete specs by DAG hash (#13598)
* environments: make shell modifications partially unconditional (#13523)
* binary distribution: relocate text files properly in relative binaries (#13578)
* bugfix: fetch prefers to fetch local mirrors over remote resources (#13545)
* environments: only write when necessary (#13546)
* bugfix: spack.util.url.join() now handles absolute paths correctly (#13488)
* sbang: use utf-8 for encoding when patching (#13490)
* Specs with quoted flags containing spaces are parsed correctly (#13521)
* targets: print a warning message before downgrading (#13513)
* Travis CI: Test Python 3.8 (#13347)
* Documentation: Database.query methods share docstrings (#13515)
* cuda: fix conflict statements for x86-64 targets (#13472)
* cpu: fix clang flags for generic x86_64 (#13491)
* syaml_int type should use int.__repr__ rather than str.__repr__ (#13487)
* elpa: prefer 2016.05.004 until sse/avx/avx2 issues are resolved (#13530)
* trilinos: temporarily constrain netcdf@:4.7.1 (#13526)

# v0.13.0 (2019-10-25)

`v0.13.0` is our biggest Spack release yet, with *many* new major features.
From facility deployment to improved environments, microarchitecture
support, and auto-generated build farms, this release has features for all of
our users.

Spack grew by over 700 packages in the past year, and the project now has
over 450 contributors.  Thanks to all of you for making this release possible.

## Major new core features
- Chaining: use dependencies from external "upstream" Spack instances
- Environments now behave more like virtualenv/conda
  - Each env has a *view*: a directory with all packages symlinked in
  - Activating an environment sets `PATH`, `LD_LIBRARY_PATH`, `CPATH`,
    `CMAKE_PREFIX_PATH`, `PKG_CONFIG_PATH`, etc. to point to this view.
- Spack detects and builds specifically for your microarchitecture
  - named, understandable targets like `skylake`, `broadwell`, `power9`, `zen2`
  - Spack knows which compilers can build for which architectures
  - Packages can easily query support for features like `avx512` and `sse3`
  - You can pick a target with, e.g. `spack install foo target=icelake`
- Spack stacks: combinatorial environments for facility deployment
  - Environments can now build cartesian products of specs (with `matrix:`)
  - Conditional syntax support to exclude certain builds from the stack
- Projections: ability to build easily navigable symlink trees environments
- Support no-source packages (BundlePackage) to aggregate related packages
- Extensions: users can write custom commands that live outside of Spack repo
- Support ARM and Fujitsu compilers

## CI/build farm support
- `spack release-jobs` can detect `package.py` changes and generate
    `.gitlab-ci.yml` to create binaries for an environment or stack
	in parallel (initial support -- will change in future release).
- Results of build pipelines can be uploaded to a CDash server.
- Spack can now upload/fetch from package mirrors in Amazon S3

## New commands/options
- `spack mirror create --all` downloads *all* package sources/resources/patches
- `spack dev-build` runs phases of the install pipeline on the working directory
- `spack deprecate` permanently symlinks an old, unwanted package to a new one
- `spack verify` chcecks that packages' files match what was originally installed
- `spack find --json` prints `JSON` that is easy to parse with, e.g. `jq`
- `spack find --format FORMAT` allows you to flexibly print package metadata
- `spack spec --json` prints JSON version of `spec.yaml`

## Selected improvements
- Auto-build requested compilers if they do not exist
- Spack automatically adds `RPATHs` needed to make executables find compiler
    runtime libraries (e.g., path to newer `libstdc++` in `icpc` or `g++`)
- setup-env.sh is now compatible with Bash, Dash, and Zsh
- Spack now caps build jobs at min(16, ncores) by default
- `spack compiler find` now also throttles number of spawned processes
- Spack now writes stage directories directly to `$TMPDIR` instead of
    symlinking stages within `$spack/var/spack/cache`.
- Improved and more powerful `spec` format strings
- You can pass a `spec.yaml` file anywhere in the CLI you can type a spec.
- Many improvements to binary caching
- Gradually supporting new features from Environment Modules v4
- `spack edit` respects `VISUAL` environment variable
- Simplified package syntax for specifying build/run environment modifications
- Numerous improvements to support for environments across Spack commands
- Concretization improvements

## Documentation
- Multi-lingual documentation (Started a Japanese translation)
- Tutorial now has its own site at spack-tutorial.readthedocs.io
  - This enables us to keep multiple versions of the tutorial around

## Deprecations
- Spack no longer supports dotkit (LLNL's homegrown, now deprecated module tool)
- `spack build`, `spack configure`, `spack diy` deprecated in favor of
    `spack dev-build` and `spack install`

## Important package changes
- 3,563 total packages (718 added since 0.12.1)
- Spack now defaults to Python 3 (previously preferred 2.7 by default)
- Much improved ARM support thanks to Fugaku (RIKEN) and SNL teams
- Support new special versions: master, trunk, and head (in addition to develop)
- Better finding logic for libraries and headers


# v0.12.1 (2018-11-13)

This is a minor bugfix release, with a minor fix in the tutorial and a `flake8` fix.

Bugfixes
* Add `r` back to regex strings in binary distribution
* Fix gcc install version in the tutorial


# v0.12.0 (2018-11-13)

## Major new features
- Spack environments
- `spack.yaml` and `spack.lock` files for tracking dependencies
- Custom configurations via command line
- Better support for linking Python packages into view directories
- Packages have more control over compiler flags via flag handlers
- Better support for module file generation
- Better support for Intel compilers, Intel MPI, etc.
- Many performance improvements, improved startup time

## License
- As of this release, all of Spack is permissively licensed under Apache-2.0 or MIT, at the user's option.
- Consents from over 300 contributors were obtained to make this relicense possible.
- Previous versions were distributed under the LGPL license, version 2.1.

## New packages
Over 2,900 packages (800 added since last year)

Spack would not be possible without our community.  Thanks to all of our
[contributors](https://github.com/spack/spack/graphs/contributors) for the
new features and packages in this release!


# v0.11.2 (2018-02-07)

This release contains the following fixes:

* Fixes for `gfortran` 7 compiler detection (#7017)
* Fixes for exceptions thrown during module generation (#7173)


# v0.11.1 (2018-01-19)

This release contains bugfixes for compiler flag handling.  There were issues in `v0.11.0` that caused some packages to be built without proper optimization.

Fixes:
* Issue #6999: FFTW installed with Spack 0.11.0 gets built without optimisations

Includes:
* PR #6415: Fixes for flag handling behavior
* PR #6960: Fix type issues with setting flag handlers
* 880e319: Upstream fixes to `list_url` in various R packages


# v0.11.0 (2018-01-17)

Spack v0.11.0 contains many improvements since v0.10.0.
Below is a summary of the major features, broken down by category.

## New packages
- Spack now has 2,178 packages (from 1,114 in v0.10.0)
- Many more Python packages (356) and R packages (471)
- 48 Exascale Proxy Apps (try `spack list -t proxy-app`)


## Core features for users
- Relocatable binary packages (`spack buildcache`, #4854)
- Spack now fully supports Python 3 (#3395)
- Packages can be tagged and searched by tags (#4786)
- Custom module file templates using Jinja (#3183)
- `spack bootstrap` command now sets up a basic module environment (#3057)
- Simplified and better organized help output (#3033)
- Improved, less redundant `spack install` output (#5714, #5950)
- Reworked `spack dependents` and `spack dependencies` commands (#4478)


## Major new features for packagers
- Multi-valued variants (#2386)
- New `conflicts()` directive (#3125)
- New dependency type: `test` dependencies (#5132)
- Packages can require their own patches on dependencies (#5476)
  - `depends_on(..., patches=<patch list>)`
- Build interface for passing linker information through Specs (#1875)
  - Major packages that use blas/lapack now use this interface
- Flag handlers allow packages more control over compiler flags (#6415)
- Package subclasses support many more build systems:
  - autotools, perl, qmake, scons, cmake, makefile, python, R, WAF
  - package-level support for installing Intel HPC products (#4300)
- `spack blame` command shows contributors to packages (#5522)
- `spack create` now guesses many more build systems (#2707)
- Better URL parsing to guess package version URLs (#2972)
- Much improved `PythonPackage` support (#3367)


## Core
- Much faster concretization (#5716, #5783)
- Improved output redirection (redirecting build output works properly #5084)
- Numerous improvements to internal structure and APIs


## Tutorials & Documentation
- Many updates to documentation
- [New tutorial material from SC17](https://spack.readthedocs.io/en/latest/tutorial.html)
  - configuration
  - build systems
  - build interface
  - working with module generation
- Documentation on docker workflows and best practices


## Selected improvements and bug fixes
- No longer build Python eggs -- installations are plain directories (#3587)
- Improved filtering of system paths from build PATHs and RPATHs (#2083, #3910)
- Git submodules are properly handled on fetch (#3956)
- Can now set default number of parallel build jobs in `config.yaml`
- Improvements to `setup-env.csh` (#4044)
- Better default compiler discovery on Mac OS X (#3427)
  - clang will automatically mix with gfortran
- Improved compiler detection on Cray machines (#3075)
- Better support for IBM XL compilers
- Better tab completion
- Resume gracefully after prematurely terminated partial installs (#4331)
- Better mesa support (#5170)


Spack would not be possible without our community.  Thanks to all of our
[contributors](https://github.com/spack/spack/graphs/contributors) for the
new features and packages in this release!


# v0.10.0 (2017-01-17)

This is Spack `v0.10.0`.  With this release, we will start to push Spack
releases more regularly.  This is the last Spack release without
automated package testing.  With the next release, we will begin to run
package tests in addition to unit tests.

Spack has grown rapidly from 422 to
[1,114 packages](https://spack.readthedocs.io/en/v0.10.0/package_list.html),
thanks to the hard work of over 100 contributors.  Below is a condensed
version of all the changes since `v0.9.1`.

### Packages
- Grew from 422 to 1,114 packages
  - Includes major updates like X11, Qt
  - Expanded HPC, R, and Python ecosystems

### Core
- Major speed improvements for spack find and concretization
- Completely reworked architecture support
  - Platforms can have front-end and back-end OS/target combinations
  - Much better support for Cray and BG/Q cross-compiled environments
- Downloads are now cached locally
- Support installations in deeply nested directories: patch long shebangs using `sbang`

### Basic usage
- Easier global configuration via config.yaml
  - customize install, stage, and cache locations
- Hierarchical configuration scopes: default, site, user
  - Platform-specific scopes allow better per-platform defaults
- Ability to set `cflags`, `cxxflags`, `fflags` on the command line
- YAML-configurable support for both Lmod and tcl modules in mainline
- `spack install` supports --dirty option for emergencies

### For developers
- Support multiple dependency types: `build`, `link`, and `run`
- Added `Package` base classes for custom build systems
  - `AutotoolsPackage`, `CMakePackage`, `PythonPackage`, etc.
  - `spack create` now guesses many more build systems
- Development environment integration with `spack setup`
- New interface to pass linking information via `spec` objects
  - Currently used for `BLAS`/`LAPACK`/`SCALAPACK` libraries
  - Polymorphic virtual dependency attributes: `spec['blas'].blas_libs`

### Testing & Documentation
- Unit tests run continuously on Travis CI for Mac and Linux
- Switched from `nose` to `pytest` for unit tests.
  - Unit tests take 1 minute now instead of 8
- Massively expanded documentation
- Docs are now hosted on [spack.readthedocs.io](https://spack.readthedocs.io)
