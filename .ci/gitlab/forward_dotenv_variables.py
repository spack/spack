import os
import re
import sys
from typing import Any, Dict, Optional, Tuple, Union

import yaml

Dotenv = Dict[str, str]
Config = Union[Dict[str, Any], str]


GITLAB_COMPONENT_EXPANTION = re.compile(r"\$\[\[.*\]\]")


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
        if GITLAB_COMPONENT_EXPANTION.match(value) is not None:
            return True
        return False


def read_dotenv(file_name: str) -> Dotenv:
    result = []
    with open(file_name, "r", encoding="utf-8") as fd:
        for field in fd:
            if field.strip()[0] == "#":
                continue

            data = field.strip("\n").split("=", 1)
            try:
                result.append((data[0], data[1]))
            except IndexError:
                print(f"Skipping bad value: {field}")

    return dict(result)


def update_local_include(config: Config) -> Tuple[Config, Optional[str]]:
    # Local paths should be converted to artifacts

    if isinstance(config, str):
        new_config = {"artifact": config, "job": "dotenv"}
        include_path = config
    else:
        if "local" not in config:
            return config, None

        new_config = {"artifact": config["local"].strip("/"), "job": "dotenv"}
        new_config.update(config).pop("local")
        include_path = new_config["artifact"]

    if os.path.exists(include_path):
        return new_config, include_path
    else:
        # If the config path is not found, then don't change anything
        return config, None


if __name__ == "__main__":
    configs = {}
    with open(sys.argv[2], "r", encoding="utf-8") as fd:
        configs[sys.argv[2]] = list(yaml.load_all(fd, Loader=yaml.Loader))

    # Pass dotenv variables to top level config variables section
    dotenv = read_dotenv(sys.argv[1])
    if dotenv:
        if "spec" in configs[sys.argv[2]][0]:
            msg = f"It appears the root config {sys.argv[2]} is a component, this is not allowed."
            raise RuntimeError(msg)

        if "variables" not in configs[sys.argv[2]][0]:
            configs[sys.argv[2]][0]["variables"] = {}
        configs[sys.argv[2]][0]["variables"].update(dotenv)

    # Update local includes to be artifact job includes
    visited_configs = set()
    while True:
        unseen_configs = dict(
            (conf, configs[conf]) for conf in configs if conf not in visited_configs
        )
        if not unseen_configs:
            break

        for config_path, documents in unseen_configs.items():
            print(f"Updating local includes for: {config_path}")
            for conf in documents:
                for idx, include in enumerate(conf.get("include", [])):
                    conf["include"][idx], included_path = update_local_include(include)

                    if included_path is None or included_path in configs:
                        continue

                    print(f"Found included config: {included_path}")
                    with open(included_path, "r", encoding="utf-8") as fd:
                        configs[included_path] = list(yaml.load_all(fd, Loader=yaml.Loader))

            # Write the updated config
            with open(config_path, "w", encoding="utf-8") as fd:
                yaml.dump_all(documents, fd, GitlabDumper, sort_keys=False, explicit_start=False)

            visited_configs.add(config_path)
