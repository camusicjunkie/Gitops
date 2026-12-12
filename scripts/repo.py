"""The repo the scripts check or write: its root, its YAML files, and how they load.

Each script imports this module directly; it sits beside them, so Python finds it
without packaging. A script built on it takes --root, so tests can point it at a fixture repo.
"""
import argparse
import os

import yaml

# The repo this module lives in; --root overrides it.
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Tool configs and hand-applied manifests (bootstrap/) and docs follow their own rules, so
# the naming and Kustomize checks pass skip=SKIP_DIRS. validate-secrets walks them too.
SKIP_DIRS = {"bootstrap", "docs"}


def parse_root(description):
    """Parse the command line and return the repo root to check, as an absolute path."""
    parser = argparse.ArgumentParser(description=description,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=REPO, help="repo to check (default: this repo)")
    return os.path.abspath(parser.parse_args().root)


def walk(root, skip=()):
    """Yield (path, is_dir) for every folder and file outside dot folders and the top-level
    skip folders, repo-relative."""
    for dirpath, dirnames, filenames in os.walk(root):
        top = dirpath == root
        dirnames[:] = sorted(d for d in dirnames
                             if not d.startswith(".") and not (top and d in skip))
        for name in dirnames:
            yield os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/"), True
        for name in sorted(filenames):
            yield os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/"), False


def yaml_files(root, skip=()):
    """Yield every YAML file outside dot folders and the top-level skip folders, repo-relative."""
    for path, is_dir in walk(root, skip):
        if not is_dir and path.endswith((".yaml", ".yml")):
            yield path


def report_parse_error(path, error):
    """Print, on one line, why PyYAML could not parse a file, with the line and column."""
    mark = getattr(error, "problem_mark", None)
    reason = " ".join((getattr(error, "problem", None) or str(error)).split())
    if mark:
        reason += f" (line {mark.line + 1}, column {mark.column + 1})"
    print(f"Cannot parse YAML: {path}: {reason}")


def load_all(root, path):
    """Return a file's YAML documents, or None after printing why it cannot be parsed."""
    try:
        with open(os.path.join(root, path), encoding="utf-8") as f:
            return list(yaml.safe_load_all(f))
    except yaml.YAMLError as e:
        report_parse_error(path, e)
        return None
