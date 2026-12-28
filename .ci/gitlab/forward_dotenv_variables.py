import os
import re
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple, Union

import yaml

Dotenv = Dict[str, str]
Config = Union[Dict[str, Any], str]


GITLAB_COMPONENT_EXPANSION = re.compile(r"\$\[\[.*\]\]")


@dataclass(frozen=True)
class GitlabReference:
    refs: List[str]


class GitlabLoader(yaml.SafeLoader):
    """Gitlab loader that handles the !reference tag."""

    def construct_reference(self, node: yaml.nodes.Node) -> GitlabReference:
        """Handle tag for !reference [ref] used by Gitlab."""
        if isinstance(node, yaml.SequenceNode):
            refs = self.construct_sequence(node)
            return GitlabReference(refs)
        value = self.construct_scalar(node)
        return GitlabReference([value])


def tag_constructor(loader: GitlabLoader, suffix: str, node: yaml.nodes.Node) -> Any:
    if suffix == "reference":
        return loader.construct_reference(node)
    raise yaml.constructor.ConstructorError(
        None, None, f"unsupported tag !{suffix}", node.start_mark
    )


GitlabLoader.add_multi_constructor("!", tag_constructor)


class GitlabDumper(yaml.SafeDumper):
    def represent_mapping(self, tag, data, flow_style=None):
        node = super().represent_mapping(tag, data, flow_style=flow_style)

        for key_node, _ in node.value:
            if isinstance(key_node, yaml.ScalarNode):
                if self._should_quote_key(key_node.value):
                    key_node.style = '"'
        return node

    def represent_scalar(self, tag, value, style=None):
        # Apply custom quoting rules to string VALUES
        style = '"' if self._gitlab_component_expansion(value) else style
        return super().represent_scalar(tag, value, style=style)

    def _should_quote_key(self, key: str) -> bool:
        return (
            any(c in key for c in ("-", " ", ":"))
            or key[:1].isdigit()
            or self._gitlab_component_expansion(key)
        )

    def _gitlab_component_expansion(self, value: str) -> bool:
        if GITLAB_COMPONENT_EXPANSION.search(value) is not None:
            return True
        return False


def reference_representer(dumper: GitlabDumper, data: GitlabReference) -> yaml.nodes.Node:
    return dumper.represent_sequence("!reference", data.refs)


GitlabDumper.add_representer(GitlabReference, reference_representer)


def read_dotenv(file_name: str) -> Dotenv:
    """Simplified dotenv reader.

    Handles blank lines and comments and single line variable assignment.

    Example.

    ```
    # Commented line

    A=1
    B=HELLO WORLD
    C=D=R
    C=  # Empty string
    X   # Empty string
    ```
    """
    result = []
    with open(file_name, "r", encoding="utf-8") as fd:
        for line in fd:
            # Skip blank lines
            variable, _, _ = line.partition("#")
            if not variable.strip():
                continue

            key, _, value = variable.strip().partition("=")
            result.append((key.strip(), value.strip()))

    return dict(result)


def update_local_include(config: Config, from_path) -> Tuple[Config, Optional[str]]:
    # Local paths should be converted to artifacts

    if isinstance(config, str):
        new_config = {"artifact": config.strip("/"), "job": "dotenv"}
    else:
        if "local" not in config:
            return config, None

        new_config = {"artifact": config["local"].strip("/"), "job": "dotenv"}
        new_config.update(config)
        new_config.pop("local")

    include_path = new_config["artifact"]
    real_include_path = os.path.join(from_path, include_path)
    if os.path.exists(real_include_path):
        return new_config, real_include_path
    else:
        # If the config path is not found, then don't change anything
        print(f"Could not find included file: {include_path} at {from_path}")
        return config, None


if __name__ == "__main__":
    """Usage: forward_dotenv_variables.py dotenv gitlab.yml [/path/to/project/root]"""
    configs = {}
    project_root = sys.argv[3] if len(sys.argv) > 3 else "."
    gl_entrypoint = os.path.join(project_root, sys.argv[2])
    with open(gl_entrypoint, "r", encoding="utf-8") as fd:
        configs[gl_entrypoint] = list(yaml.load_all(fd, Loader=GitlabLoader))

    # Pass dotenv variables to top level config variables section
    dotenv = read_dotenv(sys.argv[1])
    if dotenv:
        if not configs[gl_entrypoint] or configs[gl_entrypoint][0] is None:
            raise RuntimeError(f"Empty config: {gl_entrypoint}")

        if "spec" in configs[gl_entrypoint][0]:
            msg = (
                f"It appears the root config {gl_entrypoint} is a component, this is not allowed."
            )
            raise RuntimeError(msg)

        configs[gl_entrypoint][0]["variables"] = {
            **configs[gl_entrypoint][0].get("variables", {}),
            **dotenv,
        }

    # Update local includes to be artifact job includes
    visited_configs = set()
    config_stack = {gl_entrypoint}
    while config_stack:
        config_path = config_stack.pop()
        documents = configs[config_path]

        if config_path in visited_configs:
            continue

        visited_configs.add(config_path)

        print(f"Updating local includes for: {config_path}")
        for conf in documents:
            # Skip empty documents
            if conf is None:
                continue

            # Only update the document if there is a top level include
            # We do not modify trigger includes as they should already
            # be artifacts anyway.
            if "include" not in conf:
                continue

            # Normalize includes sections to lists.
            # This should not change the behavior of the Gitlab configuration but
            # makes looping here easier.
            includes = conf["include"]
            if not isinstance(includes, list):
                includes = [includes]

            conf["include"] = includes
            for idx, include in enumerate(includes):
                conf["include"][idx], included_path = update_local_include(include, project_root)

                if included_path is None or included_path in configs:
                    continue

                print(f"Found included config: {included_path}")
                with open(included_path, "r", encoding="utf-8") as fd:
                    configs[included_path] = list(yaml.load_all(fd, Loader=GitlabLoader))
                config_stack.add(included_path)

        # Write the updated config
        with open(config_path, "w", encoding="utf-8") as fd:
            yaml.dump_all(documents, fd, GitlabDumper, sort_keys=False, explicit_start=False)
