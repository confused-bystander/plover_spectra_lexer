""" Theory configuration: selects and layers steno rule files. """

import json
import os
import re

from spectra_lexer.resource.rules import StenoRule

BUILTIN = "plover" # Nate of the built-in theory (default rules file)
NAME_PATTERN = r"[A-Za-z0-9_-]+" # File name pattern
FLAGS = {name[3:].upper() for name in vars(StenoRule) if name.startswith("is_")}
ASTERISK_MEANINGS = ("abbreviation", "proper", "affix", "fallback")


class Theory:
    """ Settings for one theory. With no config file, this is the built-in Plover theory. """

    def __init__(self, name:str, rule_files:list, remove=(), asterisk=None) -> None:
        self.name = name
        self.rule_files = rule_files
        self.remove = list(remove)
        self.asterisk = asterisk or {}


def _require(condition:bool, path:str, message:str) -> None:
    if not condition:
        raise ValueError(f"{path}: {message}")


def _is_string_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) and v for v in value)

def validate_config(config, path:str) -> None:
    """ Check the type and spelling of everything in a theory config, including inactive theories. """
    _require(isinstance(config, dict), path, "the file must contain a JSON object")
    unknown = sorted(set(config) - {"active", "theories"})
    _require(not unknown, path, f"unknown top-level settings {unknown}")
    theories = config.get("theories", {})
    _require(isinstance(theories, dict), path, "'theories' must be an object")
    active = config.get("active", BUILTIN)
    _require(isinstance(active, str), path, "'active must be a string")
    _require(active == BUILTIN or active in theories, path, f"Unknown theory '{active}' in 'active'")
    for name, data in theories.items():
        where = f"theory '{name}'"
        _require(bool(re.fullmatch(NAME_PATTERN, name)), path, f"{where}: use letters, numbers, '-' or '_'")
        _require(isinstance(data, dict), path, f"{where} must be an object")
        unknown = sorted(set(data) - {"base", "rules", "remove", "asterisk"})
        _require(not unknown, path, f"Unknown settings in {where}: {unknown}")
        base = data.get("base")
        _require(base is None or isinstance(base, str), path, f"{where}: 'base' must be a string or null")
        _require(base is None or base == BUILTIN or base in theories, path, f"{where}: Unknown theory '{base}'")
        rules = data.get("rules", [])
        _require((isinstance(rules, str) and bool(rules)) or _is_string_list(rules), path,
                 f"{where}: 'rules' must be a file name or list of file names")
        _require(bool(base or rules), path, f"{where} needs 'rules' or 'base'")
        _require(_is_string_list(data.get("remove", [])), path, f"{where}: 'remove must be a list of rule IDs")
        asterisk = data.get("asterisk", {})
        _require(isinstance(asterisk, dict), path, f"{where}: 'asterisk must be an object")
        for key, value in asterisk.items():
            _require(key in ASTERISK_MEANINGS, path,
                     f"{where}: unknown asterisk meaning '{key}'. Use one of {list(ASTERISK_MEANINGS)}")
            valid = (isinstance(value, str) and bool(value)) or (value is False and key != "fallback")
            _require(valid, path, f"{where}: asterisk '{key}' must be text"
                                  + ("" if key == "fallback" else " or false"))


def validate_rules(data:dict, path:str) -> None:
    """ Check the shape of the raw rule data from one file. """
    for id, fields in data.items():
        _require(isinstance(fields, list) and len(fields) == 5 and all(isinstance(f, str) for f in fields),
                 path, f"rule '{id}' must be five strings: keys, letters alt, flags, description")
        unknown = sorted(set(fields[3].split()) - FLAGS)
        _require(not unknown, path, f"rule '{id}' has unknown flags {unknown}")
        _require(bool(fields[0]), path, f"rule '{id}' has no keys")


def load_theory(config_path:str, builtin_rules:str, name:str="") -> Theory:
    """ Load theory <name> (or the config's active one). A missing config file means built-in rules. """
    if not os.path.isfile(config_path):
        if name and name != BUILTIN:
            raise ValueError(f"Theory '{name}' requested, but there is no config file at {config_path}")
        return Theory(BUILTIN, [builtin_rules])
    config = _read_config(config_path)
    theories = config.get("theories", {})
    name = name or config.get("active", BUILTIN)
    folder = os.path.dirname(os.path.abspath(config_path))

    def build(t_name:str, seen:tuple) -> Theory:
        if t_name in seen:
            raise ValueError("Theory 'base' settings form a loop: " + " -> ".join(seen + (t_name,)))
        if t_name not in theories:
            if t_name == BUILTIN:
                return Theory(BUILTIN, [builtin_rules])
            raise ValueError(f"Unknown theory '{t_name}' in {config_path}")
        data = theories[t_name]
        base = data.get("base")
        parent = build(base, seen + (t_name,)) if base else Theory(t_name, [])
        rules = data.get("rules", [])
        rules = [rules] if isinstance(rules, str) else rules
        files = [os.path.join(folder,os.path.expanduser(f)) for f in rules]
        return Theory(t_name, parent.rule_files + files, parent.remove + data.get("remove", []),
                      {**parent.asterisk, **data.get("asterisk", {})})

    return build(name, ())


def merge_rules(theory:Theory, load_dict) -> dict:
    """ Merge the raw rule data from every file in the theory, then apply removals. """
    merged = {}
    for filename in theory.rule_files:
        try:
            data = load_dict(filename)
        except (OSError, ValueError, TypeError) as e:
            raise ValueError(f"Theory '{theory.name}' failed to load {filename}: {e}") from e
        validate_rules(data, filename)
        merged.update(data)
    if not merged:
        raise ValueError(f"Theory '{theory.name}' has no rules")
    for id in theory.remove:
        if id not in merged:
            raise ValueError(f"Theory '{theory.name}' removes unknown rule '{id}'")
        del merged[id]
    for id, fields in merged.items():
        for ref in re.findall(r"\((?:[^()|]*\|)?([^()|]+)\)", fields[1]):
            if ref in theory.remove:
                raise ValueError(f"Theory '{theory.name}' references removed rule '{ref}'")
    return merged


def _read_config(config_path:str) -> dict:
    if not os.path.isfile(config_path):
        return {"active": BUILTIN, "theories": {}}
    try:
        with open(config_path, encoding="utf-8") as fp:
            config = json.load(fp)
    except ValueError as e:
        raise ValueError(f"{config_path} is not a valid JSON file: {e}") from e
    validate_config(config, config_path)
    return config


def _write_config(config_path:str, config:dict) -> None:
    """ Replace the config file in one step. """
    os.makedirs(os.path.dirname(os.path.abspath(config_path)), exist_ok=True)
    temp = config_path + ".tmp"
    with open(temp, "w", encoding="utf-8") as fp:
        json.dump(config, fp, indent=2)
    os.replace(temp, config_path)


def list_theories(config_path:str) -> list:
    return [BUILTIN] + [n for n in _read_config(config_path).get("theories", {}) if n != BUILTIN]


def set_active(config_path:str, name:str) -> None:
    config = _read_config(config_path)
    config["active"] = name
    _write_config(config_path, config)


def import_theory(config_path:str, source:str, name:str, on_plover:bool, validate, replace=False) -> None:
    """ Copy a rules file next to the config and add it, but only if <validate(config_path, name)> passes.
        The existing files are left untouched on failure. The active theory is not changed. """
    if not re.fullmatch(NAME_PATTERN, name) or name.lower() == BUILTIN:
        raise ValueError("Use letters, numbers, '-' or '_' orf the name. 'plover' is reserved.")
    config = _read_config(config_path)
    theories = config.setdefault("theories", {})
    if name in theories and not replace:
        raise FileExistsError("A theory named '{name}' already exists.")
    folder = os.path.dirname(os.path.abspath(config_path))
    os.makedirs(folder, exist_ok=True)
    with open(source, "rb") as fp:
        data = fp.read()
    # Avoid overwriting an existing file since there may be a dependency
    filename, n = f"{name}.cson", 1
    while os.path.exists(os.path.join(folder, filename)):
        filename = f"{name}-{n}.cson"
        n += 1
    target = os.path.join(folder, filename)
    temp_config = config_path + ".check"
    entry = {"rules": [filename]}
    if on_plover:
        entry["base"] = BUILTIN
    theories[name] = entry
    ok = False
    try:
        with open(target, "wb") as fp:
            fp.write(data)
        _write_config(temp_config, config)
        validate(temp_config, name)
        os.replace(temp_config, config_path)
        ok = True
    finally:
        if os.path.exists(temp_config):
            os.remove(temp_config)
        if not ok and os.path.exists(target):
            os.remove(target)