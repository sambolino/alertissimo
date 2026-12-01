"""Runtime interpretation of normalized data-layer registry declarations."""

import yaml


SAFE_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def safe_load_yaml(stream, *, loader=None):
    """Use LibYAML's safe parser when installed, preserving safe constructors."""
    return yaml.load(stream, Loader=loader or SAFE_YAML_LOADER)
