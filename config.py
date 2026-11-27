#!/usr/bin/env python3
"""
Convention config for the docx2obsidian pipeline (stdlib only).

The pipeline's document-convention knobs (which Word colours/fonts mean what,
heading style ids, annotation openers, callout names, asset layout, optional
behaviour switches) are centralised here. DEFAULTS reproduce the historical
hardcoded behaviour exactly; a JSON file given via --config PATH is DEEP-MERGED
over DEFAULTS (only the keys it lists are overridden).

Importing this module has zero side effects: it only defines DEFAULTS and the
helpers below. preprocess_docx.py / postprocess.py import it, initialise their
module-level constants from load(None) at import, and re-bind them via their
_apply_config(path) when --config is passed on the CLI.

CLI:
    python3 config.py --dump   [--config PATH]   # merged JSON
    python3 config.py --emit-env [--config PATH] # shell `export` lines for the
                                                 # orchestrator-side knobs (used
                                                 # by convert_all.py's environment)
    python3 config.py --version
"""

import copy
import json
import shlex
import sys

__version__ = "1.0.0"

# Defaults == the previous hardcoded behaviour of the pipeline.
DEFAULTS = {
    "colors": {
        "highlight_hex": ["00FFFF", "00FDFF"],   # CYAN   -> ==highlight==
        "bold_hex": ["FFC000", "F0A22E"],       # ORANGE -> **bold**
        "strike_hex": ["FF0000"],               # RED    -> ~~strikethrough~~
        "italic_hex": ["808000"],               # OLIVE  -> *italic*
    },
    "fonts": {
        "mono": ["Consolas", "Courier New", "Menlo", "Liberation Mono"],
        "math": "Cambria Math",
    },
    "headings": {
        # paragraph styleIds treated as H1 (the `Heading\\d+` core of the
        # heading regex and the styles.xml w-name "title" check are NOT knobs)
        "h1_style_ids": ["Title", "PaperTitle"],
        # custom heading styleId pattern; group 1 must be the heading level
        "custom_id_pattern": "^H(\\d)",
    },
    "annotations": {
        # regex alternatives (joined verbatim) identifying the author-annotation
        # bracket groups whose split emphasis is merged (postprocess R4-3).
        # Shipped empty (dormant): the convention is deployment-specific.
        "merge_starters": [],
    },
    "callouts": {
        "pseudo_name": "pseudo",    # > [!pseudo]  (monospace pseudo-code)
        "missing_name": "missing",  # > [!missing] (chart/OLE data not extractable)
    },
    "code": {
        "fence_language": "python",  # language tag forced onto untagged code fences
    },
    "links": {
        # Manual cross-ref maps for the internal-link resolver (postprocess
        # fix_internal_links / links_to_wikilinks). Each map class exists
        # because the generic heading-text match cannot adjudicate its sites.
        # All are populated via config for corpus-specific Word bookmarks and
        # are EMPTY by default (the corresponding manual-map branch is inert).
        # manual_link_targets (F-F1/WL-C7 provenance): bookmark dest ->
        # heading slug for manual cross-refs with no dedicated heading
        # (content-justified: keeps the reader in the source section instead
        # of dangling nowhere) and for bookmarks whose name matches several
        # similar headings ambiguously (plain-root match cannot pick). Used
        # as the fallback after the link-text exact match.
        "manual_link_targets": {},
        # manual_unwrap_dests (WL-C7 provenance): malformed `#_...(...)` dests
        # with NO matching heading -> unwrap the link keeping its text (the
        # paren-garbled anchor can never navigate). Checked AFTER the F-F1
        # chain so a link-text-resolvable bookmark reuse keeps its remap.
        "manual_unwrap_dests": [],
        # manual_dest_overrides (WL-C6 provenance): adjudicated misroute
        # fixes as [raw-dest, link-text-lower, heading-slug] triples (JSON
        # cannot key a dict by a tuple; the loader rebuilds the tuple-keyed
        # map). Case: the raw dest is pandoc's digit-dropped id (from a
        # bookmark on a digit-led heading); the wave-2 F-F1(a) digit-stripped
        # match resolves it to a DIFFERENT same-word heading — a misroute
        # (the link text and the source context mean the digit-led section).
        "manual_dest_overrides": [],
    },
    "media": {
        "assets_folder": "assets",
        "per_note_subfolder": True,      # assets/<note>/<file> vs flat assets/<file>
        "path_qualified_embeds": True,   # ![[assets/<note>/<file>]] vs ![[<file>]]
        "convert_metafiles": True,       # EMF/WMF -> PNG via soffice at extract time
        "soffice_binary": "soffice",
    },
    "behaviors": {
        "strip_toc": True,               # F-P6/D1: drop TOC field + cached entries
        "comments_as_footnotes": True,   # F-P10/F-C1: Word comments -> [^cN] footnotes
        "unfence_mono_prose": True,      # R4-5/T4: whole-prose mono fences -> prose
        "demote_fancy_lists": True,      # W-P9/M2: lettered/Roman lists -> literal markers
    },
}

# config key -> env var exported by --emit-env (consumed by convert_all.py
# and, for the fence language, by fence.lua via pandoc's environment).
ENV_KNOBS = [
    ("code.fence_language", "DOCX2MD_CODE_LANG"),
    ("media.assets_folder", "DOCX2MD_ASSETS_FOLDER"),
    ("media.per_note_subfolder", "DOCX2MD_PER_NOTE_SUBFOLDER"),
    ("media.path_qualified_embeds", "DOCX2MD_PATH_QUALIFIED_EMBEDS"),
    ("media.convert_metafiles", "DOCX2MD_CONVERT_METAFILES"),
    ("media.soffice_binary", "DOCX2MD_SOFFICE"),
]

# The pandoc release this pipeline's output was byte-verified against (README
# "Version pinning"). convert_all.py warns when the resolved binary differs and
# --install-pandoc bootstraps exactly this version; CI installs the matching
# .deb. No pandoc binary is committed to the repo.
PANDOC_VERSION = "3.14"

# (sysname, machine) -> (release asset, sha256 of that asset) for
# PANDOC_VERSION, from https://github.com/jgm/pandoc/releases/tag/<version>.
# Keys use sys.platform mapped to linux|windows|darwin and platform.machine()
# normalised to x86_64|aarch64|arm64 (see convert_all.py's _pandoc_asset_key).
PANDOC_ASSETS = {
    ("linux", "x86_64"): ("pandoc-3.14-linux-amd64.tar.gz",
                          "c5f4720cdefb3f7bdc5d07202ef579feef0d1370773c873804dd8fdaa8c4f1b8"),
    ("linux", "aarch64"): ("pandoc-3.14-linux-arm64.tar.gz",
                           "c692f3d78a415741bbbac4cdbbbe26fa7edca1f43d2301b982fbf4009cc8cf7f"),
    ("windows", "x86_64"): ("pandoc-3.14-windows-x86_64.zip",
                            "0144b96e8c7b023fd382ec5ef5bdc475e873f1019d6fa72502492df2c9a94a3b"),
    ("darwin", "x86_64"): ("pandoc-3.14-x86_64-macOS.zip",
                           "891708579061e7b1c1a6ce0df30ebb3cb2b6d0ca045ed3c8554ab830c1e0c270"),
    ("darwin", "arm64"): ("pandoc-3.14-arm64-macOS.zip",
                          "58d6593884fec9d4424b641b92503c316d9c36decb2891ff8d73ae74dd3b6304"),
}


def _deep_merge(base, override):
    """Return a deep copy of base with override merged in: nested dicts are
    merged key-by-key, every other value (incl. lists) replaces wholesale."""
    out = copy.deepcopy(base)
    for key, val in (override or {}).items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], val)
        else:
            out[key] = copy.deepcopy(val)
    return out


def load(path=None):
    """Merged config: DEFAULTS deep-merged with the JSON file at `path`
    (None/"" -> plain DEFAULTS copy). Raises on unreadable/invalid JSON."""
    if not path:
        return copy.deepcopy(DEFAULTS)
    with open(path, encoding="utf-8") as fh:
        user = json.load(fh)
    if not isinstance(user, dict):
        raise ValueError("%s: config root must be a JSON object" % path)
    return _deep_merge(DEFAULTS, user)


def get(cfg, dotted, default=None):
    """Dotted-key accessor: get(cfg, "media.assets_folder")."""
    cur = cfg
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def _env_value(val):
    """Shell-safe string form of a knob value (bools -> true/false)."""
    if isinstance(val, bool):
        return "true" if val else "false"
    return str(val)


def emit_env(cfg, stream=None):
    """Print `export VAR='value'` lines for the shell-side knobs."""
    out = stream or sys.stdout
    for dotted, var in ENV_KNOBS:
        print("export %s=%s" % (var, shlex.quote(_env_value(get(cfg, dotted)))),
              file=out)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(
        description="docx2obsidian convention config (see module docstring)")
    ap.add_argument("--config", metavar="PATH", default=None,
                    help="JSON file deep-merged over the built-in defaults")
    ap.add_argument("--emit-env", action="store_true",
                    help="print shell `export` lines for the shell-side knobs")
    ap.add_argument("--dump", action="store_true", help="print the merged JSON")
    ap.add_argument("--version", action="version",
                    version="config.py " + __version__)
    args = ap.parse_args(argv)
    cfg = load(args.config)
    did = False
    if args.emit_env:
        emit_env(cfg)
        did = True
    if args.dump:
        json.dump(cfg, sys.stdout, indent=2)
        print()
        did = True
    if not did:
        ap.print_help()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
