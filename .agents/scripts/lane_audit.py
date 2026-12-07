#!/usr/bin/env python3
"""Advisory static inventory of named lane definitions, never runtime proof."""
from __future__ import annotations

import argparse
import json
import os
import re
import tomllib
from pathlib import Path

LANES = ("cheap", "default", "strong")
HARNESSES = ("codex", "claude-code", "grok-build", "antigravity")
DIRECTORIES = {
    "codex": (".codex", "CODEX_HOME", ".codex", ".toml"),
    "claude-code": (".claude", "CLAUDE_CONFIG_DIR", ".claude", ".md"),
    "grok-build": (".grok", "GROK_HOME", ".grok", ".md"),
}
# Only model identifiers, never free-form configuration values or instructions.
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")


class UnclearConfig(ValueError):
    pass


def scalar(value):
    if isinstance(value, str) and IDENTIFIER.fullmatch(value):
        return value
    raise UnclearConfig("non-simple identifier")


def toml(path):
    try:
        with path.open("rb") as stream:
            return tomllib.load(stream)
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError, ValueError):
        raise UnclearConfig("unreadable or invalid TOML") from None


def frontmatter_scalar(value, string_required):
    """Recognize only an unambiguous one-line YAML scalar."""
    if not value.strip() or any(ord(char) < 32 or 127 <= ord(char) <= 159 or char in "\u2028\u2029" for char in value):
        raise UnclearConfig("unsupported frontmatter scalar")
    if value.startswith(("'", '"')):
        quote = value[0]
        if len(value) < 2 or value[-1] != quote or quote in value[1:-1] or (
            quote == '"' and "\\" in value[1:-1]
        ):
            raise UnclearConfig("unsupported quoted frontmatter scalar")
        return value[1:-1]
    # Reject ambiguous YAML indicators, collections, mappings, and comments.
    # A plain scalar's colon is legal only when not followed by whitespace.
    if value[0] in "!&*|>@%`{[}],#-?:" or re.search(r":(?:\s|$)|\s#", value):
        raise UnclearConfig("unsupported plain frontmatter scalar")
    # YAML versions disagree on implicit typing. In required string fields,
    # reject number/date-looking values and all common boolean/null spellings.
    if string_required and (
        not re.match(r"[A-Za-z]", value)
        or value.casefold() in {"null", "true", "false", "yes", "no", "on", "off", "y", "n"}
    ):
        raise UnclearConfig("required frontmatter value is not an unambiguous string")
    return value


def markdown(path):
    try:
        with path.open(encoding="utf-8") as stream:
            if stream.readline().rstrip("\r\n") != "---":
                raise UnclearConfig("missing frontmatter")
            fields = {}
            seen = set()
            for line in stream:
                line = line.rstrip("\r\n")
                if line == "---":
                    return fields
                if not line.strip() or line.startswith("#"):
                    continue
                # This is a deliberately narrow grammar, not a YAML parser.
                # Even unrelated unsupported syntax makes the header unknown.
                match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_-]*): +(.+?) *", line)
                if not match:
                    raise UnclearConfig("unsupported frontmatter field")
                key, value = match.groups()
                if key in seen:
                    raise UnclearConfig("duplicate frontmatter field")
                seen.add(key)
                value = frontmatter_scalar(value, key in {"name", "model", "description"})
                if key == "description":
                    if not value.strip():
                        raise UnclearConfig("missing description")
                    fields[key] = True
                elif key in {"name", "model"}:
                    fields[key] = scalar(value)
            raise UnclearConfig("unterminated frontmatter")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError):
        raise UnclearConfig("unreadable Markdown") from None


def at(data, *keys):
    for key in keys:
        if data is None:
            return None
        if not isinstance(data, dict):
            raise UnclearConfig("configuration is not a table")
        data = data.get(key)
    return data


def result(lane, definitions, status, source=None, model=None, note=None):
    return {
        "lane": lane,
        "definitions": definitions,
        "status": status,
        "configuration_source": source,
        "configured_model": model,
        "observed_model": None,
        "observation": "not_observed",
        "note": note,
    }


def inventory_lane(harness, lane, project, personal, suffix, environ):
    read = toml if suffix == ".toml" else markdown
    definitions = {}
    try:
        for scope, directory in (("project", project), ("personal", personal)):
            definition = read(directory / "agents" / (lane + suffix))
            if definition is not None:
                if definition.get("name") != lane:
                    raise UnclearConfig("named definition does not declare this lane")
                if not definition.get("description"):
                    raise UnclearConfig("missing required description")
                if harness == "codex" and any(
                    not isinstance(definition.get(field), str) or not definition[field].strip()
                    for field in ("description", "developer_instructions")
                ):
                    raise UnclearConfig("missing or invalid required definition fields")
                model = definition.get("model")
                definitions[scope] = scalar(model) if model is not None else None
        if len(definitions) == 2 and harness != "claude-code":
            return result(lane, definitions, "unknown", note="both definitions exist; confirm active name in harness")

        # Claude Code documents project > user for named definitions; higher
        # managed/session layers are outside static inventory.
        scope = "project" if "project" in definitions else "personal" if "personal" in definitions else None
        model = definitions.get(scope)
        if harness == "claude-code":
            env_model = environ.get("CLAUDE_CODE_SUBAGENT_MODEL")
            force = environ.get("CLAUDE_CODE_SUBAGENT_MODEL_FORCE")
            if force and force != "0":
                return result(lane, definitions, "unknown", note="forced subagent model environment is active; confirm native selection")
            if model == "inherit":
                return result(lane, definitions, "inherit", scope, note="definition asks for parent model")
            if model:
                return result(lane, definitions, "configured", scope, model)
            if env_model:
                return result(lane, definitions, "fallback_configured", "environment", scalar(env_model))

        elif harness == "codex":
            configs = [(name, toml(directory / "config.toml")) for name, directory in (("project", project), ("personal", personal))]
            for _, config in configs:
                if at(config, "agents", "enabled") is False:
                    return result(lane, definitions, "unknown", note="a static config disables subagents; confirm active runtime policy")
            if model:
                return result(lane, definitions, "configured", scope, model)
            # Config files are candidate sources, not the effective merged
            # runtime profile. Do not choose between differing defaults.
            defaults = [(name, scalar(value)) for name, config in configs
                        if (value := at(config, "agents", "default_subagent_model")) is not None]
            if len({value for _, value in defaults}) > 1:
                return result(lane, definitions, "unknown", note="conflicting static subagent defaults")
            if defaults:
                name, value = defaults[0]
                return result(lane, definitions, "fallback_configured", name + "_config", value)

        elif harness == "grok-build":
            user_config = toml(personal / "config.toml")
            project_config = toml(project / "config.toml")
            if at(project_config, "subagents") is not None:
                return result(lane, definitions, "unknown", note="project TOML subagent settings are not documented as effective; confirm user pin")
            if at(user_config, "subagents", "enabled") is False:
                return result(lane, definitions, "unknown", note="user config disables subagents")
            if at(user_config, "subagents", "toggle", lane) is False:
                return result(lane, definitions, "unknown", note="user config disables this lane")
            pin = at(user_config, "subagents", "models", lane)
            if pin is not None and scope:
                return result(lane, definitions, "configured", "personal_config", scalar(pin))
            if model:
                return result(lane, definitions, "configured", scope, model)
            if pin is not None:
                return result(lane, definitions, "unknown", note="model pin has no named lane definition")
            # Roles and managed layers are not resolved by this inventory.
            if at(user_config, "subagents", "roles", lane) is not None:
                return result(lane, definitions, "unknown", note="role model resolution is outside named-agent inventory")

        return result(lane, definitions, "inherit", scope,
                      note="no model pin found; confirm parent or active runtime fallback")
    except UnclearConfig as exc:
        return result(lane, definitions, "unknown", note=str(exc))


def audit(harness, repo_root, home=None, environ=None):
    environ = os.environ if environ is None else environ
    if harness == "antigravity":
        lanes = [result(lane, {}, "unknown", note="native lane mechanism unverified; use manual handoff") for lane in LANES]
    else:
        project_dir, environment_key, personal_dir, suffix = DIRECTORIES[harness]
        personal = (Path(home) / personal_dir if home is not None
                    else Path(environ.get(environment_key) or (Path.home() / personal_dir)))
        project = Path(repo_root) / project_dir
        lanes = [inventory_lane(harness, lane, project, personal, suffix, environ) for lane in LANES]
    return {
        "harness": harness,
        "coverage": "static_named_definitions_only",
        "lanes": lanes,
        "native_confirmation_required": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--harness", choices=HARNESSES, required=True)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--home", type=Path, help="Inspect an explicit user's home instead of environment/default config roots")
    args = parser.parse_args()
    if not args.repo_root.is_dir():
        parser.error("--repo-root must be a directory")
    print(json.dumps(audit(args.harness, args.repo_root, args.home), indent=2))


if __name__ == "__main__":
    main()
