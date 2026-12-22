..
   Copyright Spack Project Developers. See COPYRIGHT file for details.

   SPDX-License-Identifier: (Apache-2.0 OR MIT)

.. meta::
   :description lang=en:
      Learn how to configure Spack using its flexible YAML-based system. This guide covers the different configuration scopes and provides links to detailed documentation for each configuration file, helping you customize Spack to your specific needs.

.. _configuration:

Configuration Files
===================

Spack has many configuration files.
Here is a quick list of them, in case you want to skip directly to specific docs:

* :ref:`concretizer.yaml <concretizer-options>`
* :ref:`config.yaml <config-yaml>`
* :ref:`include.yaml <include-yaml>`
* :ref:`mirrors.yaml <mirrors>`
* :ref:`modules.yaml <modules>`
* :ref:`packages.yaml <packages-config>` (including :ref:`compiler configuration <compiler-config>`)
* :ref:`repos.yaml <repositories>`
* :ref:`toolchains.yaml <toolchains>`

You can also add any of these as inline configuration in the YAML manifest file (``spack.yaml``) describing an :ref:`environment <environment-configuration>`.

YAML Format
-----------

Spack configuration files are written in YAML.
We chose YAML because it's human-readable but also versatile in that it supports dictionaries, lists, and nested sections.
For more details on the format, see `yaml.org <https://yaml.org>`_.
Here is an example ``config.yaml`` file:

.. code-block:: yaml

   config:
     install_tree:
       root: $data_home/installs
     build_stage:
     - $tempdir/$user/spack-stage
     - $state_home/stage

Each Spack configuration file is nested under a top-level section corresponding to its name.
So, ``config.yaml`` starts with ``config:``, ``mirrors.yaml`` starts with ``mirrors:``, etc.

.. tip::

   Validation and autocompletion of Spack config files can be enabled in your editor using `JSON Schema Store <https://www.schemastore.org/>`_.

.. index::
   single: scope; defaults
   single: scope; system
   single: scope; site
   single: scope; user
   :name: configuration-scopes

Configuration Scopes
--------------------

Spack pulls configuration data from files in several directories.
There are multiple configuration scopes.
From lowest to highest precedence:

#. **defaults**: Stored in ``$(prefix)/etc/spack/defaults/``.
   These are the "factory" settings.
   Users should generally not modify the settings here, but should override them in other configuration scopes.
   The defaults here will change from version to version of Spack.

#. **system**: Stored in ``/etc/spack/``.
   These are settings for this machine or for all machines on which this file system is mounted.
   The system scope overrides the defaults scope.
   It can be used for settings idiosyncratic to a particular machine, such as the locations of compilers or external packages.
   Be careful when modifying this scope, as changes here affect all Spack users on a machine.
   Before putting configuration here, instead consider using the ``site`` scope, which only affects the spack instance it's part of.

#. **site**: Stored in ``$(prefix)/etc/spack/site/``.
   Settings here affect only *this instance* of Spack, and they override the defaults and system scopes.
   The site scope is intended for site-wide settings on multi-user machines (e.g., for a common Spack instance).

#. **plugin**: Read from a Python package's entry points.
   Settings here affect all instances of Spack running with the same Python installation.
   This scope takes higher precedence than site, system, and default scopes.

#. **user**: Stored in the home directory: ``~/.config/spack/``.
   These settings affect all instances of Spack and take higher precedence than site, system, plugin, or defaults scopes.

#. **spack**: Stored in ``$(prefix)/etc/spack/``.
   Settings here affect only *this instance* of Spack, and they override ``user`` and lower configuration scopes.
   This is intended for project-specific or single-user spack installations.
   This is the topmost built-in spack scope, and modifying it gives you full control over configuration scopes.
   For example, it defines the ``user``, ``site``, and ``system`` scopes, so you can use it to remove them completely if you want.

#. **environment**: When using Spack :ref:`environments`, Spack reads additional configuration from the environment file.
   See :ref:`environment-configuration` for further details on these scopes.
   Environment scopes can be referenced from the command line as ``env:name`` (e.g., to reference environment ``foo``, use ``env:foo``).

#. **custom**: Stored in a custom directory specified by ``--config-scope``.
   If multiple scopes are listed on the command line, they are ordered from lowest to highest precedence.

#. **command line**: Build settings specified on the command line take precedence over all other scopes.

.. note::

   Spack may create a ``layout`` scope in ``$(prefix)/etc/spack/layout/`` for generated settings associated with migration or isolation.
   It sits just above ``defaults``, but below ``system``, ``site``, ``plugin``, ``user``, and ``spack``.
   A fresh Spack instance has no layout scope; it is created only when needed.
   The directory and its files take their permissions from ``$(prefix)/etc/spack/`` rather than from the umask of whoever ran the command, so that other users of a shared instance can read them.
   See :ref:`where_spack_writes_data`.

Each configuration directory may contain several configuration files, such as ``config.yaml``, ``packages.yaml``, or ``mirrors.yaml``.
When configurations conflict, settings from higher-precedence scopes override lower-precedence settings.

All of these except ``spack`` and ``defaults`` are initially empty, so you don't have to think about the others unless you need them.
The most commonly used scopes are ``environment``, ``user``, and ``spack``.
If you forget, you can always see the available configuration scopes in order of precedence with the ``spack config scopes`` command::

    > spack config scopes -p
    Scope                  Path
    command_line
    spack                  /home/username/spack/etc/spack/
    spack:isolate          /home/username/spack/etc/spack/isolate/
    spack:standard_scopes  /home/username/spack/etc/spack/standard_scopes/
    user                   /home/username/.config/spack/
    site                   /home/username/spack/etc/spack/site/
    system                 /etc/spack/
    layout                 /home/username/spack/etc/spack/layout/
    defaults               /home/username/spack/etc/spack/defaults/
    defaults:darwin        /home/username/spack/etc/spack/defaults/darwin/
    defaults:base          /home/username/spack/etc/spack/defaults/base/
    _builtin

``spack:isolate`` and ``spack:standard_scopes`` hold the ``include.yaml`` files that define the other scopes (see :ref:`include-yaml`); they are listed because they are included, but normally hold no settings of their own.

Commands that modify scopes (e.g., ``spack compilers``, ``spack repo``, ``spack external find``, etc.) take a ``--scope=<name>`` parameter that you can use to control which scope is modified.
By default, they modify the highest-precedence available scope that is not read-only (like `defaults`).

.. index::
   single: scope; custom
   :name: custom-scopes

Custom scopes
^^^^^^^^^^^^^

You may add configuration scopes directly on the command line with the ``--config-scope`` argument, or ``-C`` for short.
Custom command-line scopes override any active environments, as well as the ``defaults``, ``system``, ``site``, ``user``, and ``spack`` scopes,

For example, the following adds two configuration scopes, named ``scope-a`` and ``scope-b``, to a ``spack spec`` command:

.. code-block:: spec

   $ spack -C ~/myscopes/scope-a -C ~/myscopes/scope-b spec ncurses

Custom scopes come *after* the ``spack`` command and *before* the subcommand, and they specify a single path to a directory containing configuration files.
You can add the same configuration files to that directory that you can add to any other scope (e.g., ``config.yaml``, ``packages.yaml``, etc.).

If multiple scopes are provided:

#. Each must be preceded with the ``--config-scope`` or ``-C`` flag.
#. They must be ordered from lowest to highest precedence.

Example: scopes for release and development
"""""""""""""""""""""""""""""""""""""""""""

Suppose that you need to support simultaneous building of release and development versions of ``mypackage``, where ``mypackage`` depends on ``pkg-a``, which in turn depends on ``pkg-b``.
You could create the following files:

.. code-block:: yaml
   :caption: ``~/myscopes/release/packages.yaml``
   :name: code-example-release-packages-yaml

   packages:
     mypackage:
       prefer: ["@1.7"]
     pkg-a:
       prefer: ["@2.3"]
     pkg-b:
       prefer: ["@0.8"]

.. code-block:: yaml
   :caption: ``~/myscopes/develop/packages.yaml``
   :name: code-example-develop-packages-yaml

   packages:
     mypackage:
       prefer: ["@develop"]
     pkg-a:
       prefer: ["@develop"]
     pkg-b:
       prefer: ["@develop"]

You can switch between ``release`` and ``develop`` configurations using configuration arguments.
You would type ``spack -C ~/myscopes/release`` when you want to build the designated release versions of ``mypackage``, ``pkg-a``, and ``pkg-b``, and you would type ``spack -C ~/myscopes/develop`` when you want to build all of these packages at the ``develop`` version.

Example: swapping MPI providers
"""""""""""""""""""""""""""""""

Suppose that you need to build two software packages, ``pkg-a`` and ``pkg-b``.
For ``pkg-b`` you want a newer Python version and a different MPI implementation than for ``pkg-a``.
You can create different configuration scopes for use with ``pkg-a`` and ``pkg-b``:

.. code-block:: yaml
   :caption: ``~/myscopes/pkg-a/packages.yaml``
   :name: code-example-pkg-a-packages-yaml

   packages:
     python:
       require: ["@3.11"]
     mpi:
       require: [openmpi]

.. code-block:: yaml
   :caption: ``~/myscopes/pkg-b/packages.yaml``
   :name: code-example-pkg-b-packages-yaml

   packages:
     python:
       require: ["@3.13"]
     mpi:
       require: [mpich]


.. index::
   single: scope; plugin
   :name: plugin-scopes

Plugin scopes
^^^^^^^^^^^^^

.. note::
   Python version >= 3.8 is required to enable plugin configuration.

Spack can be made aware of configuration scopes that are installed as part of a Python package.
To do so, register a function that returns the scope's path to the ``"spack.config"`` entry point.
Consider the Python package ``my_package`` that includes Spack configurations:

.. code-block:: console

  my-package/
  ├── src
  │   ├── my_package
  │   │   ├── __init__.py
  │   │   └── spack/
  │   │   │   └── config.yaml
  └── pyproject.toml

Adding the following to ``my_package``'s ``pyproject.toml`` will make ``my_package``'s ``spack/`` configurations visible to Spack when ``my_package`` is installed:

.. code-block:: toml

   [project.entry_points."spack.config"]
   my_package = "my_package:get_config_path"

The function ``my_package.get_config_path`` (matching the entry point definition) in ``my_package/__init__.py`` might look like:

.. code-block:: python

   import importlib.resources


   def get_config_path():
       dirname = importlib.resources.files("my_package").joinpath("spack")
       if dirname.exists():
           return str(dirname)

.. index::
   single: scope; platform-specific
   :name: platform-scopes

Platform-specific Configuration
-------------------------------

.. warning::

   Prior to v1.0, each scope above -- except environment scopes -- had a corresponding platform-specific scope (e.g., ``defaults/linux``, ``system/windows``).
   This can now be accomplished through a suitably placed :ref:`include.yaml <include-yaml>` file.

There is often a need for platform-specific configuration settings.
For example, on most platforms, GCC is the preferred compiler.
However, on macOS (darwin), Clang often works for more packages, and is set as the default compiler.
This configuration is set in ``$(prefix)/etc/spack/defaults/darwin/packages.yaml``, which is included by ``$(prefix)/etc/spack/defaults/include.yaml``.
Since it is an included configuration of the ``defaults`` scope, settings in the ``defaults`` scope will take precedence.

For example, if ``$(prefix)/etc/spack/defaults/include.yaml`` contains:

.. code-block:: yaml

   include:
   - path: "${platform}"
     optional: true
   - path: base

then, on macOS (``darwin``), configuration settings for files under the ``$(prefix)/etc/spack/defaults/darwin`` directory would be picked up if they are present.
Because ``${platform}`` is above the ``base`` include in the list, ``${platform}`` settings will override anything in ``base`` if there are conflicts.

.. note::

   You can get the name to use for ``<platform>`` by running ``spack arch --platform``.

Platform-specific configuration files can similarly be set up for any other scope by creating an ``include.yaml`` similar to the one above for ``defaults`` -- under the appropriate configuration paths (see :ref:`config-overrides`) and creating a subdirectory with the platform name that contains the configurations.

.. index::
   single: scope; precedence
   :name: config-scope-precedence

Scope Precedence
----------------

When Spack queries for configuration parameters, it searches in higher-precedence scopes first.
So, settings in a higher-precedence file can override those with the same key in a lower-precedence one.
For list-valued settings, Spack merges lists by *prepending* items from higher-precedence configurations to items from lower-precedence configurations by default.
Completely ignoring lower-precedence configuration options is supported with the ``::`` notation for keys (see :ref:`config-overrides` below).

.. note::

   Settings in a scope take precedence over those provided in any included configuration files (i.e., files listed in :ref:`include.yaml <include-yaml>` or an ``include:`` section in ``spack.yaml``).

There are also special notations for string concatenation and precedence override:

* ``+:`` will force *prepending* strings or lists.
  For lists, this is the default behavior.
* ``-:`` works similarly, but for *appending* values.

See :ref:`config-prepend-append` for more details.

Simple keys
^^^^^^^^^^^

Let's look at an example of overriding a single key in a Spack configuration file.
If your configurations look like this:

.. code-block:: yaml
   :caption: ``$(prefix)/etc/spack/defaults/config.yaml``
   :name: code-example-defaults-config-yaml

   config:
     install_tree:
       root: $data_home/installs
     build_stage:
     - $tempdir/$user/spack-stage
     - $state_home/stage


.. code-block:: yaml
   :caption: ``~/.config/spack/config.yaml``
   :name: code-example-user-config-yaml

   config:
     install_tree:
       root: /some/other/directory


Spack will only override ``install_tree`` in the ``config`` section, and will take the site preferences for other settings.
You can see the final, combined configuration with the ``spack config get <configtype>`` command:

.. code-block:: console
   :emphasize-lines: 3

   $ spack config get config
   config:
     install_tree:
       root: /some/other/directory
     build_stage:
     - $tempdir/$user/spack-stage
     - $state_home/stage


.. _config-prepend-append:

String Concatenation
^^^^^^^^^^^^^^^^^^^^

Above, the user ``config.yaml`` *completely* overrides specific settings in the default ``config.yaml``.
Sometimes, it is useful to add a suffix/prefix to a path or name.
To do this, you can use the ``-:`` notation for *append* string concatenation at the end of a key in a configuration file.
For example:

.. code-block:: yaml
   :emphasize-lines: 1
   :caption: ``~/.config/spack/config.yaml``
   :name: code-example-append-install-tree

   config:
     install_tree:
       root-: /my/custom/suffix/

Spack will then append to the lower-precedence configuration under the ``root`` key:

.. code-block:: console

   $ spack config get config
   config:
     install_tree:
       root: /some/other/directory/my/custom/suffix
     build_stage:
     - $tempdir/$user/spack-stage
     - $state_home/stage


Similarly, ``+:`` can be used to *prepend* to a path or name:

.. code-block:: yaml
   :emphasize-lines: 1
   :caption: ``~/.config/spack/config.yaml``
   :name: code-example-prepend-install-tree

   config:
     install_tree:
       root+: /my/custom/suffix/


.. index::
   single: config override
   single: :: (config override)
   :name: config-overrides

Overriding configuration values
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Above, the user ``config.yaml`` only overrides specific settings in the default ``config.yaml``.
Sometimes, it is useful to *completely* override lower-precedence settings.
To do this, you can use *two* colons at the end of a key in a configuration file.
For example:

.. code-block:: yaml
   :emphasize-lines: 1
   :caption: ``~/.config/spack/config.yaml``
   :name: code-example-override-config-section

   config::
     install_tree:
       root: /some/other/directory

Spack will ignore all lower-precedence configuration under the ``config::`` section:

.. code-block:: console

   $ spack config get config
   config:
     install_tree:
       root: /some/other/directory

Similarly,

.. code-block:: yaml
   :emphasize-lines: 2
   :caption: ``~/.config/spack/config.yaml``
   :name: code-example-override-install-tree

   config:
     install_tree::
       root: /some/other/directory

Will override all config settings within the ``install_tree`` sub-section.


List-valued settings
^^^^^^^^^^^^^^^^^^^^

Let's revisit the ``config.yaml`` example one more time.
The ``build_stage`` setting's value is an ordered list of directories:

.. code-block:: yaml
   :caption: ``$(prefix)/etc/spack/defaults/config.yaml``
   :name: code-example-defaults-build-stage

   config:
     build_stage:
     - $tempdir/$user/spack-stage
     - $state_home/stage


Suppose the user configuration adds its *own* list of ``build_stage`` paths:

.. code-block:: yaml
   :caption: ``~/.config/spack/config.yaml``
   :name: code-example-user-build-stage

   config:
     build_stage:
     - /lustre-scratch/$user/spack
     - ~/mystage


Spack will first look at the paths in the defaults ``config.yaml``, then the paths in the user's ``~/.config/spack/config.yaml``.
The list in the higher-precedence scope is *prepended* to the defaults.
``spack config get config`` shows the result:

.. code-block:: console
   :emphasize-lines: 5-8

   $ spack config get config
   config:
     install_tree:
       root: /some/other/directory
     build_stage:
     - /lustre-scratch/$user/spack
     - ~/mystage
     - $tempdir/$user/spack-stage
     - $state_home/stage


As in :ref:`config-overrides`, the higher-precedence scope can *completely* override the lower-precedence scope using ``::``.
So if the user config looked like this:

.. code-block:: yaml
   :emphasize-lines: 1
   :caption: ``~/.config/spack/config.yaml``
   :name: code-example-override-build-stage

   config:
     build_stage::
     - /lustre-scratch/$user/spack
     - ~/mystage


The merged configuration would look like this:

.. code-block:: console
   :emphasize-lines: 5-6

   $ spack config get config
   config:
     install_tree:
       root: /some/other/directory
     build_stage:
       - /lustre-scratch/$user/spack
       - ~/mystage


.. _config-file-variables:

Config File Variables
---------------------

Spack understands several variables which can be used in config file paths wherever they appear.
There are three sets of these variables: Spack-specific variables, environment variables, and user path variables.
Spack-specific variables and environment variables are both indicated by prefixing the variable name with ``$``.
User path variables are indicated at the start of the path with ``~`` or ``~user``.

Spack-specific variables
^^^^^^^^^^^^^^^^^^^^^^^^

Spack understands over a dozen special variables.
These are:

* ``$env``: name of the currently active :ref:`environment <environments>`
* ``$spack``: path to the prefix of this Spack installation
* ``$spack_instance_id``: hash distinguishing co-installed Spack instances
* ``$data_home``: the selected ``config:locations:data`` path
* ``$state_home``: the selected ``config:locations:state`` path
* ``$cache_home``: the selected ``config:locations:cache`` path
* ``$tempdir``: default system temporary directory (as specified in Python's `tempfile.tempdir <https://docs.python.org/2/library/tempfile.html#tempfile.tempdir>`_ variable.
* ``$user``: name of the current user
* ``$user_cache_path``: legacy alias for ``$cache_home``
* ``$architecture``: the architecture triple of the current host, as detected by Spack.
* ``$arch``: alias for ``$architecture``.
* ``$platform``: the platform of the current host, as detected by Spack.
* ``$operating_system``: the operating system of the current host, as detected by the ``distro`` Python module.
* ``$os``: alias for ``$operating_system``.
* ``$target``: the ISA target for the current host, as detected by ArchSpec.
  E.g.
  ``skylake`` or ``neoverse-n1``.
* ``$target_family``.
  The target family for the current host, as detected by ArchSpec.
  E.g.
  ``x86_64`` or ``aarch64``.
* ``$date``: the current date in the format YYYY-MM-DD
* ``$spack_short_version``: the Spack version truncated to the first components.


Note that, as with shell variables, you can write these as ``$varname`` or with braces to distinguish the variable from surrounding characters: ``${varname}``.
Their names are also case insensitive, meaning that ``$SPACK`` works just as well as ``$spack``.
These special variables are substituted first, so any environment variables with the same name will not be used.

Environment variables
^^^^^^^^^^^^^^^^^^^^^

After Spack-specific variables are evaluated, environment variables are expanded.
These are formatted like Spack-specific variables, e.g., ``${varname}``.
You can use this to insert environment variables in your Spack configuration.

User home directories
^^^^^^^^^^^^^^^^^^^^^

Spack performs Unix-style tilde expansion on paths in configuration files.
This means that tilde (``~``) will expand to the current user's home directory, and ``~user`` will expand to a specified user's home directory.
The ``~`` must appear at the beginning of the path, or Spack will not expand it.

.. _configuration_environment_variables:

Environment Modifications
-------------------------

Spack allows users to prescribe custom environment modifications in a few places within its configuration files.
Every time these modifications are allowed, they are specified as a dictionary, like in the following example:

.. code-block:: yaml

   environment:
     set:
       LICENSE_FILE: "/path/to/license"
     unset:
     - CPATH
     - LIBRARY_PATH
     append_path:
       PATH: "/new/bin/dir"

The possible actions that are permitted are ``set``, ``unset``, ``append_path``, ``prepend_path``, and finally ``remove_path``.
They all require a dictionary of variable names mapped to the values used for the modification, with the exception of ``unset``, which requires just a list of variable names.
No particular order is ensured for the execution of each of these modifications.

Seeing Spack's Configuration
----------------------------

With so many scopes overriding each other, it can sometimes be difficult to understand what Spack's final configuration looks like.

Spack provides two useful ways to view the final "merged" version of any configuration file: ``spack config get`` and ``spack config blame``.

.. _cmd-spack-config-get:

``spack config get``
^^^^^^^^^^^^^^^^^^^^

``spack config get`` shows a fully merged configuration file, taking into account all scopes.
For example, to see the fully merged ``config.yaml``, you can type:

.. code-block:: console

   $ spack config get config
   config:
     debug: false
     checksum: true
     verify_ssl: true
     dirty: false
     build_jobs: 8
     install_tree:
       root: $data_home/installs
     template_dirs:
     - $spack/templates
     directory_layout: {architecture}/{compiler.name}-{compiler.version}/{name}-{version}-{hash}
     build_stage:
     - $tempdir/$user/spack-stage
     - $state_home/stage
     source_cache: $data_home/downloads
     misc_cache: $cache_home/$spack_instance_id/cache
     locks: true

Likewise, this will show the fully merged ``packages.yaml``:

.. code-block:: console

   $ spack config get packages

You can use this in conjunction with the ``-C`` / ``--config-scope`` argument to see how your scope will affect Spack's configuration:

.. code-block:: console

   $ spack -C /path/to/my/scope config get packages


.. _cmd-spack-config-blame:

``spack config blame``
^^^^^^^^^^^^^^^^^^^^^^

``spack config blame`` functions much like ``spack config get``, but it shows exactly which configuration file each setting came from.
If you do not know why Spack is behaving a certain way, this command can help you track down the source of the configuration:

.. code-block:: console

   $ spack --insecure -C ./my-scope -C ./my-scope-2 config blame config
   ==> Warning: You asked for --insecure. Will NOT check SSL certificates.
   ---                                                   config:
   _builtin                                                debug: False
   /home/myuser/spack/etc/spack/defaults/config.yaml:72    checksum: True
   command_line                                            verify_ssl: False
   ./my-scope-2/config.yaml:2                              dirty: False
   _builtin                                                build_jobs: 8
   ./my-scope/config.yaml:2                                install_tree: /path/to/some/tree
   /home/myuser/spack/etc/spack/defaults/config.yaml:23    template_dirs:
   /home/myuser/spack/etc/spack/defaults/config.yaml:24    - $spack/templates
   /home/myuser/spack/etc/spack/defaults/config.yaml:28    directory_layout: {architecture}/{compiler.name}-{compiler.version}/{name}-{version}-{hash}
   /home/myuser/spack/etc/spack/defaults/config.yaml:49    build_stage:
   /home/myuser/spack/etc/spack/defaults/config.yaml:50    - $tempdir/$user/spack-stage
   /home/myuser/spack/etc/spack/defaults/config.yaml:51    - $state_home/stage
   /home/myuser/spack/etc/spack/defaults/config.yaml:57    source_cache: $data_home/downloads
   /home/myuser/spack/etc/spack/defaults/config.yaml:62    misc_cache: $cache_home/$spack_instance_id/cache
   /home/myuser/spack/etc/spack/defaults/config.yaml:86    locks: True

You can see above that the ``build_jobs`` and ``debug`` settings are built-in and are not overridden by a configuration file.
The ``verify_ssl`` setting comes from the ``--insecure`` option on the command line.
The ``dirty`` and ``install_tree`` settings come from the custom scopes ``./my-scope`` and ``./my-scope-2``, and all other configuration options come from the default configuration files that ship with Spack.

.. _local-config-overrides:

Overriding Local Configuration
------------------------------

Spack's ``system`` and ``user`` scopes provide ways for administrators and users to set global defaults for all Spack instances, but for use cases where one wants a clean Spack installation, these scopes can be undesirable.
For example, users may want to opt out of global system configuration, or they may want to ignore their own home directory settings when running in a continuous integration environment.

Spack also, by default, keeps various caches and user data in XDG-compliant locations under ``~/.local/share/spack``, ``~/.local/state/spack``, and ``~/.cache/spack``, but users may want to override these locations.
See :ref:`where_spack_writes_data` for details.

Spack provides three environment variables that allow you to override or opt out of configuration locations:

.. envvar:: SPACK_CONFIG_HOME
.. envvar:: SPACK_USER_CONFIG_PATH

   Override the path to use for the ``user`` scope (``~/.config/spack`` by default).
   ``SPACK_USER_CONFIG_PATH`` is the name this variable had before Spack 1.3 and is still honored, at lower precedence than ``SPACK_CONFIG_HOME``.

.. envvar:: SPACK_SYSTEM_CONFIG_PATH

   Override the path to use for the ``system`` scope (``/etc/spack`` by default).

.. envvar:: SPACK_DISABLE_LOCAL_CONFIG

   Set this environment variable to completely disable **both** the system and user configuration directories.
   Spack will then only consider its own defaults and ``site`` configuration locations
   (including the ``spack``, ``layout``, and ``isolate`` scopes).

And three that move the default data locations, as the first candidates in ``config:locations`` (see :ref:`locations_config`):

.. envvar:: SPACK_DATA_HOME
.. envvar:: SPACK_STATE_HOME
.. envvar:: SPACK_CACHE_HOME

   Override ``$data_home``, ``$state_home`` and ``$cache_home`` respectively (``~/.local/share/spack``, ``~/.local/state/spack`` and ``~/.cache/spack`` by default).
   The XDG variables ``XDG_DATA_HOME``, ``XDG_STATE_HOME`` and ``XDG_CACHE_HOME`` (with ``/spack`` appended) are honored at lower precedence, as is ``XDG_CONFIG_HOME`` for the ``user`` scope.
   A leading ``~`` is expanded; a relative path is an error.

.. envvar:: SPACK_USER_CACHE_PATH

   Before Spack 1.3, the location of all per-user data (``~/.spack`` by default).
   Still honored as a candidate for ``$cache_home`` only, below ``SPACK_CACHE_HOME``: it no longer moves the bootstrap store, package repositories or test stages, which follow ``$state_home`` and ``$data_home``.

Isolating Spack instances
-------------------------

If you want your spack instance to be completely independent of any others on the system (avoiding sharing of config or caches), then you can use ``spack isolate`` (described later) - which handles all components - or by modifying environment variables and editing config.

Using ``spack isolate``
^^^^^^^^^^^^^^^^^^^^^^^

``spack isolate --path ISO_PATH`` provides a mechanism for isolating a single Spack instance from the user's home directory (configs in ``~/.config/spack`` and resources in ``~/.local/share/spack``, ``~/.local/state/spack``, and ``~/.cache/spack``).
It modifies the current Spack instance by redirecting the ``user`` scope and resources into ``ISO_PATH``.
This is implemented through configuration scopes, so higher-precedence scopes can override the generated settings for individual resources.
This facilitates working with many independent Spack instances without worrying about overlapping configuration.
``spack isolate --undo`` reverts the changes to Spack made by ``spack isolate``.

``spack isolate --self`` is a shortcut that isolates Spack to its own prefix: configuration added with ``spack config add`` and other config modifying commands goes to ``$spack/etc/spack/isolate/user/``, and data normally written to the home directory is written to ``$spack/isolate/``.

Concretely, ``spack isolate`` writes a scope in ``$spack/etc/spack/isolate/`` whose ``include.yaml`` *replaces* the standard list of included scopes (see :ref:`include-yaml`) with:

#. ``user``: ``ISO_PATH`` (or ``$spack/etc/spack/isolate/user`` for ``--self``), writable;
#. ``isolate_layout``: ``$spack/etc/spack/isolate/layout``, generated;
#. ``layout``: ``$spack/etc/spack/layout``, generated by the :ref:`migration <where_spack_writes_data>` if any.

The ``site`` and ``system`` scopes are not included, and ``SPACK_DISABLE_LOCAL_CONFIG`` has no effect on the isolated ``user`` scope.
The generated ``config.yaml`` sets ``config:locations:data|state|cache`` to ``ISO_PATH``.
If the file ``ISO_PATH/config.yaml`` already exists or the config requires migration information for resources from a pre-1.3 Spack, the ``config.yaml`` is written into the ``isolate_layout`` scope.
If the path ``ISO_PATH`` is clean, the ``config.yaml`` is written into the new ``user`` scope to make it easier to customize.

.. note::

   For an upgraded older Spack instance (pre-1.3), installs, environments, GPG keys, and licenses in their pre-1.3 locations inside ``$spack`` (``opt/spack``, ``var/spack/environments``, ``opt/spack/gpg``, ``var/spack/gpg``, ``etc/spack/licenses``) are not moved to the isolate path; running ``spack isolate`` as the first command after updating does not ask about migrating them, and an isolated instance never does.
   Instead, the generated configuration points at them where they are, in ``isolate_layout`` if no migration decision had been recorded, or in the migration's own ``layout`` scope otherwise.
   ``spack isolate --undo`` removes only the isolate scope; if the instance holds such resources and no migration decision was recorded, the next command asks.

   Because ``spack isolate`` runs with the new default locations, it does not see an un-migrated ``~/.spack`` or the old environments of the instance.

**Upgrading an isolation made with Spack 1.2 or earlier.**
The old ``spack isolate`` edited the tracked file ``$spack/etc/spack/include.yaml``, which ``git pull`` refuses to overwrite.
Either undo the isolation with the old Spack first (``spack isolate --undo``, which also deletes a ``--self`` target), or keep the target and run ``git checkout etc/spack/include.yaml`` before pulling, then re-create the isolation with

.. code-block:: console

   $ spack isolate --path ISO_PATH --reuse-old
   $ spack isolate --self --reuse-old

``--reuse-old`` accepts an existing target and leaves the ``config.yaml``, ``repos.yaml`` and ``bootstrap.yaml`` in it byte for byte intact (writing the generated locations to ``isolate_layout`` instead), so that explicit repository destinations and other settings from the old isolation keep applying.
It cannot be combined with ``--overwrite``, which deletes and replaces an existing target.

With default config and environment variables
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: console

  $ export SPACK_DISABLE_LOCAL_CONFIG=true
  $ export SPACK_DATA_HOME=/path1
  $ export SPACK_STATE_HOME=/path2
  $ export SPACK_CACHE_HOME=/path3
  # path1/2/3 can all be the same

With config
^^^^^^^^^^^

.. code-block:: console

   $ spack config get config
   config:
     locations:
       data: path1
       state: path2
       cache: path3
       # path1/2/3 can all be the same

   $ cat etc/spack/include.yaml
   # Override this list to remove the isolate scope
   include: []

This is effectively what ``spack isolate`` does, but you can exert more control over specifics (e.g. by only isolating specific components, or isolating them to different directories).

.. _other-environment-variables:

Other environment variables
---------------------------

A handful of additional environment variables influence Spack's runtime behavior:

.. envvar:: SPACK_ROOT

   Set by ``setup-env.sh`` (and friends) to the root of the Spack checkout.
   Used in shell integrations and may be referenced by users in paths such as
   ``$SPACK_ROOT/etc/spack``.

.. envvar:: SPACK_PYTHON

   The Python interpreter ``bin/spack`` should use.
   If unset, ``bin/spack`` searches ``python3``, ``python``, then ``python2``.

.. envvar:: SPACK_ENV

   Set by ``spack env activate`` to the path of the active environment.
   Unset by ``spack env deactivate``.
   Read by Spack itself and useful for shell prompts and scripts.
   If it names the pre-1.3 location of a :ref:`migrated environment
   <migrated-environments>`, Spack uses the migrated copy.

.. envvar:: SPACK_COLOR

   Controls ANSI color output: ``auto`` (default), ``always``, or ``never``.

.. envvar:: SPACK_BACKTRACE

   When set, Spack prints a Python traceback for every exception
   (equivalent to passing ``--backtrace`` / ``-t`` on the command line).

.. envvar:: SPACK_STACKTRACE

   When set, Spack adds a stack trace to every printed ``tty`` statement
   (equivalent to passing ``--stacktrace`` on the command line).

.. envvar:: SPACK_GNUPGHOME

   Override the GnuPG home directory used by ``spack gpg`` and buildcache
   signing.
   When unset, Spack uses ``config:gpg_path``, which defaults to
   ``$data_home/gpg``.
   When set, the :ref:`migration <where_spack_writes_data>` of a pre-1.3
   instance leaves its GPG data in the legacy locations under ``$spack``.

.. envvar:: SPACK_AUTOMIGRATE_YES

   Set to ``1`` or ``true`` to approve the :ref:`migration
   <where_spack_writes_data>` of a pre-1.3 instance's environments, GPG data
   and licenses without a prompt, e.g. in scripts. Any other value does not
   approve.

.. envvar:: SPACK_GREP

   Override the ``grep`` binary used by ``spack pkg grep``.
   Useful for substituting a faster alternative such as ``ripgrep`` or
   ``ugrep``.

.. envvar:: SPACK_PAGER

   Set the pager command for long interactive output, for example ``export SPACK_PAGER='less -R'``.
   Spack accepts a command with arguments and quoted paths.
   It uses :envvar:`PAGER` when ``SPACK_PAGER`` is unset.
   Set ``SPACK_PAGER`` to an empty string to disable paging even when ``PAGER`` is set.
   If neither variable supplies a command, Spack writes directly to the terminal.

   Paging applies to help and human-readable reports such as ``spack list``, ``spack find``, ``spack info``, and ``spack config get``.
   For ``spack concretize``, only the final spec report is paged, after the environment lockfile is written.
   Spack starts the pager only when the output exceeds the available terminal rows, both stdin and stdout are terminals, and ``TERM`` is different from ``dumb``.
   Color settings still apply.
   Use a pager that can display ANSI colors, such as ``less -R``, to see them.
   If the pager fails to start, Spack writes the output directly.

.. envvar:: PAGER

   Standard pager command used when :envvar:`SPACK_PAGER` is unset.
