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


def parse_args(description, *arguments):
    """Parse the command line: --root plus each (flag, add_argument keywords) in arguments.
    Return the parsed arguments, with root as an absolute path."""
    parser = argparse.ArgumentParser(description=description,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=REPO, help="repo to check (default: this repo)")
    for flag, keywords in arguments:
        parser.add_argument(flag, **keywords)
    args = parser.parse_args()
    args.root = os.path.abspath(args.root)
    return args


def parse_root(description):
    """Parse the command line and return the repo root to check, as an absolute path."""
    return parse_args(description).root


def skipped_folder(folders, skip=()):
    """Whether a repo-relative folder, given as its list of names, is or sits in a dot folder
    or a top-level skip folder. walk() and the git-tree readers share this rule."""
    return (bool(folders) and folders[0] in skip) or any(f.startswith(".") for f in folders)


def walk(root, skip=()):
    """Yield (path, is_dir) for every folder and file outside dot folders and the top-level
    skip folders, repo-relative."""
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root).replace(os.sep, "/")
        parent = [] if rel == "." else rel.split("/")
        dirnames[:] = sorted(d for d in dirnames if not skipped_folder(parent + [d], skip))
        for name in dirnames:
            yield os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/"), True
        for name in sorted(filenames):
            yield os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/"), False


def yaml_files(root, skip=()):
    """Yield every YAML file outside dot folders and the top-level skip folders, repo-relative."""
    for path, is_dir in walk(root, skip):
        if not is_dir and path.endswith((".yaml", ".yml")):
            yield path


def api_group(doc):
    """The API group of a manifest's apiVersion: "apps" for apps/v1, "" for the core v1."""
    api = str(doc.get("apiVersion") or "")
    return api.rsplit("/", 1)[0] if "/" in api else ""


def is_kind(doc, group, kind):
    """Whether doc is a manifest of kind in API group group ("" for the core group).
    The group tells Flux's Kustomization from Kustomize's kustomization.yaml."""
    return isinstance(doc, dict) and doc.get("kind") == kind and api_group(doc) == group


def documents(root, skip=()):
    """Yield (path, document) for every mapping in the YAML files yaml_files() yields, and
    (path, None) once for a file that cannot be parsed, after printing why."""
    for path in yaml_files(root, skip):
        docs = load_all(root, path)
        if docs is None:
            yield path, None
            continue
        for doc in docs:
            if isinstance(doc, dict):
                yield path, doc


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
