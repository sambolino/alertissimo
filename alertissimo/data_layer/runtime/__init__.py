"""Runtime interpretation of normalized data-layer registry declarations."""

from functools import lru_cache
from io import BytesIO, StringIO

import yaml


SAFE_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


@lru_cache(maxsize=2)
def _unique_key_loader(base):
    """Keep both safe parsers strict without modifying PyYAML's global classes."""
    class UniqueKeyLoader(base):
        def construct_mapping(self, node, deep=False):
            self.flatten_mapping(node)
            result = {}
            for key_node, value_node in node.value:
                key = self.construct_object(key_node, deep=deep)
                try:
                    duplicate = key in result
                except TypeError as exc:
                    raise yaml.constructor.ConstructorError(
                        "while constructing a mapping", node.start_mark,
                        "found unhashable key", key_node.start_mark,
                    ) from exc
                if duplicate:
                    raise yaml.constructor.ConstructorError(
                        "while constructing a mapping", node.start_mark,
                        f"duplicate YAML key {key!r}", key_node.start_mark,
                    )
                result[key] = self.construct_object(value_node, deep=deep)
            return result

    return UniqueKeyLoader


def safe_load_yaml(stream, *, loader=None, source=None):
    """Load safe YAML with unique keys and retain filenames for hashed byte loads."""
    if source is not None and isinstance(stream, (str, bytes)):
        stream = BytesIO(stream) if isinstance(stream, bytes) else StringIO(stream)
        stream.name = str(source)
    return yaml.load(stream, Loader=_unique_key_loader(loader or SAFE_YAML_LOADER))
