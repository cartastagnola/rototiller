import os
import pathlib
import json
import subprocess
import sys
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

from chia.types.blockchain_format.program import Program
from chia.wallet.puzzles.load_clvm import compile_clvm
from clvm_tools_rs import binutils as _binutils_rs


def bu_disassemble(prog) -> str:
    """The text of a program, with clvm_tools_rs (the same text as clvm_tools' disassemble,
    checked on the 5,173 programs of the catalog on 2026-11-25; about 5 times faster)"""
    return _binutils_rs.disassemble_generic(bytes(prog))


# The puzzle sources are in puzzle_sources.json, next to this script, under "sources": a list
# with one object per source. Every source is built from the whole history of its repo (the history
# engine, below): each version of each puzzle file is a build. An object, e.g.
#   {"name": "tibet", "url": "https://github.com/Yakuhito/tibet.git", "subdir": "clsp"}
# Fields:
#   "name":     the project tag: the prefix of the catalog names (--<name>-...) and the
#               catalog file catalog/puzzles/<name>.json; no "-" in it
#   "url":      the Git URL of the repo
#   "subdir":   the folder of the repo with the puzzle files ("" for the repo root), or a list
#               of folders (a repo that moved them: ["chia/wallet/puzzles", "src/wallet/puzzles"])
#   "note":     what the source is and why its options are set, for people only (JSON has no
#               comments): the code never reads it
# Optional fields:
#   "language": "chialisp" (default: .clsp and .clvm files with a (mod ...)), "rue" (.rue
#               files, compiled with the rue-cli version each commit pins, see rue_compiler) or
#               "chialisp-23" (modern Chialisp with modules, compiled with the chialisp
#               package: one puzzle per export)
#   "repo":     the name of the clone in CACHE_DIR (<repo>.git, default: "name"): two sources of
#               the same repo share one clone
#   "include_dirs": folders to search for included files besides the repo's own (found by file
#               name): {"repo": <name>, "path": <folder>} is a folder of another source's repo,
#               at its latest commit
#   "markdown_puzzles": puzzles written inside a markdown file (e.g. a CHIP) instead of a
#               .clsp file. A list of {"file": <.md path in the repo>, "section": <heading
#               text>, "name": <puzzle name>}, the puzzle is the first code block under that
#               heading. A source with "markdown_puzzles" builds only them
#   "compiled_dir": the folder of the repo with the committed <file>.hex, when it is not next
#               to the file (dist_dir in a Rue.toml); a * in it is the first folder under
#               "subdir" of the file ("*/compiled": contracts/v18/compiled for
#               contracts/v18/puzzles/x.rue). The folder is flat, unless it ends in "/**": then it
#               mirrors the folders of "subdir" ("puzzles/compiled/**": puzzles/compiled/a/x.rue.hex
#               for puzzles/a/x.rue)
#   "exclude":  files or folders of "subdir" that are not built (e.g. test puzzles), paths
#               relative to "subdir", a * matches any one folder ("*/puzzles/testing")
#   "files":    only these files of "subdir" are built (paths relative to "subdir", * too)
#   "name_priority": a number, 0 when missing: a puzzle hash built by more projects takes the
#               name of the project with the highest one (assemble_catalog). Set only when a
#               duplicate gets a name we do not want
#   "hashes_only": the catalog gets only the name, puzzle hash and sources of each puzzle,
#               not its code (CODE_FIELDS): for repos whose license does not allow copying
#               the code. Rototiller never reads the code from the catalog (the coin screen
#               shows the coin's own puzzle reveal)
SOURCES_FILE = pathlib.Path(__file__).parent.resolve() / "puzzle_sources.json"
with open(SOURCES_FILE, "r") as _f:
    _SOURCES_JSON = json.load(_f)
SOURCES = _SOURCES_JSON["sources"]

# The hardcoded puzzles are in the same file, under "hardcoded": puzzles that are not in a file
# of a source, written there as compiled bytecode. A hardcoded puzzle keeps its name even when a
# source builds it too (assemble_catalog). An object, e.g.
#   {"name": "identity", "source": "clvm", "note": "The program 1: ...",
#    "puzzle_hash": "4bf5...", "bytecode": "01", "clvm": "(mod args args)"}
# Fields:
#   "name", "source": the catalog name is --<source>-<name> (a source of its own, like the
#                  ones under "sources": "clvm", "sdk"; "chain" for a puzzle found on chain whose
#                  author is not known, its project set to unknown in the puzzle overrides)
#   "note":        what the puzzle is and where it was found, for people only
#   "puzzle_hash": checked against the bytecode when the catalog is built
#   "bytecode":    the compiled puzzle, as hex
# Optional fields:
#   "clvm":        the source written by hand, checked to compile to the same puzzle hash
#   "source_url":  a link to the file the bytecode comes from, for code that today's
#                  compilers build to another hash (instead of "clvm")
#   "repo", "commit", "path": where the bytecode was found (a file of that repo)
# "repo", "commit", "path" and "source_url" go in the puzzle's "sources", see source_item.
HARDCODED_PUZZLES = _SOURCES_JSON["hardcoded"]

# All the puzzles of chia-wallet-sdk (commit ed584e3) are in the catalog now. In the sdk most
# of them are only hex constants in Rust: pub const NAME: [u8; N] = hex!(...) with NAME_HASH
# next to it; the standard ones come from the chia-puzzles crate (the cni source).
# Where each one was found:
#   - Rue puzzles of slot-machine: slot_machine_rue; ANY_METADATA_UPDATER: slot_machine
#   - Rue puzzles of the reward distributor: reward_distributor_rue;
#     P2_PARENT_PUZZLE: reward_distributor (p2_parent_v2)
#   - P2_CONTROLLER_PUZZLE_PUZZLE and P2_EIP712_MESSAGE_PUZZLE: chip_0037
#   - STREAM_PUZZLE: streaming
#   - DELEGATION_LAYER_PUZZLE and WRITER_LAYER_PUZZLE: dig_datalayer
#   - OPTION_CONTRACT: chip_0045
#   - INDEX_WRAPPER, EIP712_MEMBER and FORCE_SINGLETON_RECREATION: hardcoded (no official
#     source found; solslot builds EIP712_MEMBER too)
#   - XCH_CAT_MAKER_PUZZLE and RESERVE_FINALIZER_DEFAULT_RESERVE_AMOUNT_FROM_STATE_PROGRAM (the
#     program 1) and DL_METADATA_UPDATER_PUZZLE (the program 11): hardcoded, named
#     --clvm-identity and --clvm-third_argument
#   - NONCE_WRAPPER_PUZZLE: same program of INDEX_WRAPPER
# FORCE_SINGLETON_RECREATION_HASH is a hash, not a program.


SCRIPT_DIR = pathlib.Path(__file__).parent.resolve()


def data_dir() -> pathlib.Path:
    """Where the local data goes (the clones, the builds: git-ignored, one place only): the
    folder of ROTO_PUZZLE_DATA when it is set; inside a roto checkout <repo>/db/puzzles, whoever
    runs the script (roto or a person); else the folder of this script"""
    if os.environ.get("ROTO_PUZZLE_DATA"):
        return pathlib.Path(os.environ["ROTO_PUZZLE_DATA"]).resolve()
    repo = SCRIPT_DIR.parents[1]
    if (repo / "src" / "CONFtiller.py").exists():
        return repo / "db" / "puzzles"
    return SCRIPT_DIR


DATA_DIR = data_dir()
# Local directory where shallow clones are cached between runs.
# Delete this directory if you want to force a fresh download.
CACHE_DIR = DATA_DIR / "repo_sources"


def load_clvm_from_file(clvm_path, search_paths=None):
    """Compile a .clsp file to a temporary hex file, load it, then delete the
    hex file. The hex file is outside the repo: some repos have their own
    <file>.clsp.hex committed, it must not be overwritten or deleted."""
    if search_paths is None:
        search_paths = []

    full_path = pathlib.Path(clvm_path)
    parent_path = full_path.parent

    # a new folder for every file: the hex file must not exist before compiling
    with tempfile.TemporaryDirectory() as tmp_dir:
        hex_path = pathlib.Path(tmp_dir) / f"{full_path.name}.hex"
        compile_clvm(
            full_path,
            hex_path,
            search_paths=[parent_path, *search_paths],
        )
        with open(hex_path, "r", encoding="utf-8") as file:
            clvm_blob = bytes.fromhex(file.read())

    return Program.from_bytes(clvm_blob)


def build_hardcoded_puzzles():
    """Catalog entries of HARDCODED_PUZZLES, with the same fields of the compiled ones"""
    store = {}
    for puzzle in HARDCODED_PUZZLES:
        prog = Program.fromhex(puzzle["bytecode"])
        puzzle_hash = str(prog.get_tree_hash())
        if puzzle_hash != puzzle["puzzle_hash"]:
            raise ValueError(f"{puzzle['name']}: puzzle hash {puzzle_hash} != {puzzle['puzzle_hash']}")
        # the clvm is written here, not taken from a repo: check it is the same puzzle
        if "clvm" in puzzle:
            with tempfile.TemporaryDirectory() as tmp_dir:
                clsp_path = pathlib.Path(tmp_dir) / "puzzle.clsp"
                clsp_path.write_text(puzzle["clvm"])
                clvm_hash = str(load_clvm_from_file(clsp_path).get_tree_hash())
            if clvm_hash != puzzle_hash:
                raise ValueError(f"{puzzle['name']}: the clvm compiles to {clvm_hash}, not {puzzle_hash}")
        name = f"--{puzzle['source']}-{puzzle['name']}"
        source = {"name": name, "source": puzzle["source"], "hardcoded": True}
        source.update({key: puzzle[key] for key in ("repo", "commit", "path") if key in puzzle})
        if "source_url" in puzzle:
            source["url"] = puzzle["source_url"]
        folders, short_name = name_parts_of_name(name)
        store[puzzle_hash] = {
            "file_name": None,
            "name": name,
            "short_name": short_name,
            "folders": folders,
            "puzzle_hash": puzzle_hash,
            "bytecode": prog.to_json_dict(),
            "bytecode_disassembled": bu_disassemble(prog),
            "clvm": puzzle.get("clvm"),
            "sources": [source],
        }
    return store


def markdown_code_block(text, section, md_path="the markdown file"):
    """Text of the first ``` code block under the heading *section* of a markdown text (the
    file md_path, for the errors), before the next heading of the same or higher level"""
    lines = text.splitlines()
    start = level = None
    for i, line in enumerate(lines):
        hashes = len(line) - len(line.lstrip("#"))
        if hashes and line[hashes:].strip() == section:
            start, level = i + 1, hashes
            break
    if start is None:
        raise ValueError(f"heading '{section}' not found in {md_path}")
    block = None
    for line in lines[start:]:
        hashes = len(line) - len(line.lstrip("#"))
        if block is None:
            if hashes and hashes <= level and line[hashes:].startswith(" "):
                break  # next section, no code block
            if line.startswith("```"):
                block = []
        elif line.startswith("```"):
            return "\n".join(block) + "\n"
        else:
            block.append(line)
    raise ValueError(f"no code block under '{section}' in {md_path}")


def git_output(repo_path: pathlib.Path, *args, text=True):
    """Output of a git command run in the clone repo_path"""
    return subprocess.run(["git", "-C", str(repo_path), *args], check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=text).stdout


# the files of a commit that pin the version of the Rue compiler, see rue_version_of
RUE_VERSION_FILES = ("Rue.toml", "Cargo.lock")


# the compiled versions of each Rue source, build/rue_compiles/<source>.json (git-ignored, like
# the cache of the chialisp ones; until 2026-11-24 it was compiled/, committed): a version in it
# is built without the compiler. Made again when it is missing (cargo and the rue-cli versions)
RUE_COMPILES_DIR = SCRIPT_DIR / "build" / "rue_compiles"


def rue_version_of(repo_path, files, subdir, parsed):
    """The version of the Rue compiler a commit pins: [compiler] version of its Rue.toml, else
    the rue-compiler package of its Cargo.lock (a Rust program that compiles its .rue files
    itself, like pot-potato); the file in subdir first, then the one at the repo root. None
    when nothing pins it. files is {path: blob} of the commit, parsed caches the files read
    (by blob)"""
    import tomllib

    for file_name in RUE_VERSION_FILES:
        for folder in dict.fromkeys([subdir, ""]):
            blob = files.get(f"{folder}/{file_name}" if folder else file_name)
            if blob is None:
                continue
            if blob not in parsed:
                try:
                    parsed[blob] = tomllib.loads(git_output(repo_path, "cat-file", "-p", blob))
                except (tomllib.TOMLDecodeError, UnicodeDecodeError):
                    parsed[blob] = {}
            if file_name == "Rue.toml":
                version = parsed[blob].get("compiler", {}).get("version")
            else:
                version = next((package.get("version") for package in parsed[blob].get("package", [])
                                if package.get("name") == "rue-compiler"), None)
            if version:
                return version
    return None


def rue_project_root(repo_path, files, subdir, parsed):
    """The folder of the Rue project a commit has: the folder of a Rue.toml with an "entrypoint"
    ([compiler] entrypoint), in subdir first, then at the repo root; None when there is none (the
    files are compiled one by one). In a project the files are modules of one program (super,
    imports): they compile only together"""
    import tomllib

    for folder in dict.fromkeys([subdir, ""]):
        blob = files.get(f"{folder}/Rue.toml" if folder else "Rue.toml")
        if blob is None:
            continue
        if blob not in parsed:
            try:
                parsed[blob] = tomllib.loads(git_output(repo_path, "cat-file", "-p", blob))
            except (tomllib.TOMLDecodeError, UnicodeDecodeError):
                parsed[blob] = {}
        if parsed[blob].get("compiler", {}).get("entrypoint"):
            return folder
    return None


_rue_compilers = {}  # version -> its rue program, None if it can not be installed
_rue_lock = threading.Lock()  # one install at a time (sources are built side by side)


def rue_compiler(version: str):
    """The rue program of rue-cli <version>, installed with cargo into build/rue/<version> the
    first time a source needs it (about 20 s, 3 MB; it needs cargo and the internet). rue-cli
    has no --version, the folder tells the version. None when cargo is missing or the install
    fails: a warning is printed, once"""
    import shutil

    with _rue_lock:
        return _rue_compiler(version, shutil)


def _rue_compiler(version: str, shutil):
    if version not in _rue_compilers:
        root = BUILD_DIR / "rue" / version
        program = root / "bin" / "rue"
        if not program.exists():
            cargo = shutil.which("cargo")
            if cargo is None:
                print(f"  [warn] cargo (Rust) not found: rue-cli {version} can not be installed", file=sys.stderr)
            else:
                print(f"  installing rue-cli {version} with cargo into {root} …")
                result = subprocess.run(
                    [cargo, "install", "--quiet", "--locked", "--root", str(root), "rue-cli", "--version", version],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                if result.returncode != 0:
                    print(f"  [warn] cargo install rue-cli {version} failed: {result.stderr.strip()[-500:]}",
                          file=sys.stderr)
        _rue_compilers[version] = program if program.exists() else None
    return _rue_compilers[version]


def compile_rue(program, file_name: str, code: bytes, project: dict = None):
    """Compile one .rue file (rue build --hex) in a temporary folder, so the result depends only
    on what is written there and the compiler version (the key of the cache): on its own, or
    with project ({path: bytes}: the files of its Rue project, Rue.toml included; file_name is
    then its path in the project). The Program, or None for a library (no main). Raises
    ValueError with the compiler's errors"""
    with tempfile.TemporaryDirectory() as tmp_dir:
        for rel, data in (project or {file_name: code}).items():
            target = pathlib.Path(tmp_dir) / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        result = subprocess.run([str(program), "build", "--hex", file_name], cwd=tmp_dir,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if result.returncode == 0 and result.stdout.split():
        return Program.fromhex(result.stdout.split()[-1])
    if "No `main` function" in result.stderr:
        return None
    errors = [line for line in result.stderr.splitlines() if line.startswith("Error")]
    raise ValueError("; ".join(errors) or result.stderr.strip() or f"rue exited with {result.returncode}")


# The catalog: one <project>.json per project (the project tag of the names: a source of
# SOURCES, or the "source" of a hardcoded puzzle), keyed by puzzle hash. A puzzle hash built by
# more projects is one entry, in the file of the project of its name, with all their sources.
# It is computed again on every run from the builds (assemble_catalog); the puzzle overrides of the
# last run are kept by puzzle hash. Read by roto with CONFtiller.load_known_puzzles
CATALOG_DIR = SCRIPT_DIR / "catalog" / "puzzles"


# the builds of each source and the compile caches, written on every run (git-ignored)
BUILD_DIR = DATA_DIR / "build"


# the code of a puzzle in a catalog entry: a "hashes_only" source (see SOURCES) does not store it
CODE_FIELDS = ("bytecode", "bytecode_disassembled", "clvm")


# the fields set by hand on a puzzle, in catalog/overrides/puzzle_overrides.json (by lineage, keyed by
# the catalog name, and by puzzle hash: see resources/puzzles/README.md): roto merges them into
# the catalog when it loads it. The builder never writes them: it lists what to check
# (puzzle_overrides_report)
PUZZLE_OVERRIDES_FILE = SCRIPT_DIR / "catalog" / "overrides" / "puzzle_overrides.json"
OVERRIDE_FIELDS = ("family", "puzzle_type", "custody", "issuance", "project", "inner_arg", "inner_arg_from")
# the keys of an entry about the entry itself, not fields (as CONFtiller.OVERRIDE_ENTRY_NOTES): the
# name, who wrote it ("person", an AI's model id, "unknown"), the date a person checked it, and
# for a lineage entry how many builds the lineage had when its fields were last looked at
OVERRIDE_ENTRY_NOTES = ("name", "by", "checked", "builds_seen")


# The parameters of a mod: puzzle_overrides_report checks with it that the curried argument at a
# lineage's inner_arg has the same name in every build (and copy_puzzle_overrides, not called).
def mod_parameters(source):
    """The parameters of the (mod ...) of a chialisp source, in order: the curried arguments
    are the first ones. A destructured parameter, (A B), is its text; a dotted rest ends the
    list. None when there is no (mod (...)) in the source (Rue, a chialisp-23 module, a
    hardcoded puzzle without clvm)."""
    if not source:
        return None
    tokens = [t for t in re.findall(r'"(?:[^"\\]|\\.)*"|;[^\n]*|\(|\)|[^\s()]+', source)
              if not t.startswith(";")]
    start = next((i for i in range(len(tokens) - 2)
                  if tokens[i] == "(" and tokens[i + 1] == "mod" and tokens[i + 2] == "("), None)
    if start is None:
        return None
    params, depth, current = [], 0, []
    for token in tokens[start + 2:]:
        if token == "(":
            depth += 1
            if depth > 1:
                current.append(token)
            continue
        if token == ")":
            depth -= 1
            if depth == 0:
                return params
            current.append(token)
            if depth == 1:
                params.append(" ".join(current).replace("( ", "(").replace(" )", ")"))
                current = []
            continue
        if depth == 1:
            if token == ".":
                return params
            params.append(token)
        else:
            current.append(token)
    return None  # unbalanced


# Not called since 2026-11-22: the builder copies no puzzle override any more, it only lists the new
# builds of a lineage with puzzle overrides (puzzle_overrides_report). Kept as the copy rule, in case a copy
# comes back: it wrote fields_from and copied the fields of build 1 to later builds, which gave 10
# wrong custody ANYONE out of 15 copies.
def copy_puzzle_overrides(old: dict, old_hash: str, new: dict) -> list:
    """Copy the puzzle overrides of old (the previous version of a puzzle) to new (the version
    built from a changed source), and return the lines of the checklist printed at the end.
    - OVERRIDE_FIELDS are copied;
    - inner_arg is a position among the curried arguments, a code change can move it: it is
      copied (with inner_arg_from) only when the parameter at that position has the same
      name in the old and the new source, else it is dropped (the custody walk stops at
      this layer: CONTRACT, until it is set by hand);
    - new gets "fields_from": old_hash, the code never reads it: remove it once checked."""
    copied = [field for field in OVERRIDE_FIELDS if field in old]
    for field in copied:
        new[field] = old[field]
    lines = []
    if "inner_arg" in old:
        position = old["inner_arg"]
        name_at = lambda params: params[position - 1] if params and len(params) >= position else None
        before, after = name_at(mod_parameters(old.get("clvm"))), name_at(mod_parameters(new.get("clvm")))
        if before is not None and before == after:
            new["inner_arg"] = position
            if "inner_arg_from" in old:
                new["inner_arg_from"] = old["inner_arg_from"]
            copied.append(f"inner_arg {position} ({before})")
        else:
            lines.append(f"inner_arg {position} NOT copied: parameter {position} was {before or '(not read)'}, "
                         f"now {after or '(not read)'}: set inner_arg by hand, custody is CONTRACT until then")
    if copied:
        lines.insert(0, f"copied: {', '.join(copied)}")
    if copied or lines:
        new["fields_from"] = old_hash
        lines.insert(0, f"fields from {old['name']} ({old_hash})")
    return lines


def read_catalog(folder=CATALOG_DIR) -> dict:
    """The catalog in one dict (as roto reads it, CONFtiller.load_known_puzzles): the files in
    name order, each in its own order (the versions of a name are in the same file, the newest
    last: previous_version)"""
    catalog = {}
    for path in sorted(pathlib.Path(folder).glob("*.json")):
        with open(path, "r") as f:
            for puzzle_hash, entry in json.load(f).items():
                if puzzle_hash in catalog:
                    raise ValueError(f"puzzle hash {puzzle_hash} is in two catalog files ({path.name})")
                catalog[puzzle_hash] = entry
    return catalog


def project_of_name(name: str) -> str:
    """The project tag of a catalog name, --<project>-<the rest> (a project tag has no -)"""
    match = re.match(r"--([^-]+)-", name)
    if match is None:
        raise ValueError(f"{name}: a catalog name is --<project>-<name>")
    return match.group(1)


def write_catalog(catalog: dict, folder=CATALOG_DIR) -> list:
    """Write each entry to the file of the project of its name, by name and then by build.
    Only the files whose text changes are written, each through a .tmp file (a crash can not
    leave a truncated file); the file of a project with no entry left is removed. Return the
    names of the files written or removed"""
    by_project = {}
    order = lambda item: (item[1]["name"], item[1].get("build", {}).get("n", 0), item[0])
    for puzzle_hash, entry in sorted(catalog.items(), key=order):
        by_project.setdefault(project_of_name(entry["name"]), {})[puzzle_hash] = entry
    folder = pathlib.Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for path in sorted(folder.glob("*.json")):
        if path.stem not in by_project:
            path.unlink()
            written.append(f"{path.name} (removed)")
    for project, entries in sorted(by_project.items()):
        path = folder / f"{project}.json"
        text = json.dumps(entries, indent=4)
        if path.exists() and path.read_text() == text:
            continue
        tmp_file = path.with_name(path.name + ".tmp")
        tmp_file.write_text(text)
        os.replace(tmp_file, path)
        written.append(path.name)
    return written

# --- the history engine -----------------------------------------------------------------------
# Every source is built from the whole history of its repo, every branch and tag: each version
# of each puzzle file is a build, a puzzle hash. The engine walks the commits that touch the
# source's folders (one bare clone per repo, CACHE_DIR/<repo>.git), lists each commit's files
# and builds the files that changed with the builder of the source's language:
#   chialisp     .clsp and .clvm files that have a (mod ...), compiled with chia's compiler
#   chialisp-23  .clsp files, compiled with the chialisp package: one build per export
#   rue          .rue files, compiled with the rue-cli version the commit pins
#   markdown     the code blocks of "markdown_puzzles" (a CHIP), compiled as chialisp
# Next to the compiled program, the .hex the repo committed for the file is read (the output of
# the compiler of that time: what went on chain). Each source item keeps both hashes,
# compiled_hash and committed_hex_hash; when they differ both programs are builds, except for a
# file in a modern dialect (chialisp-23, *standard-cl-2x*): its compile is not reproducible, so
# with a committed .hex only that one is a build (SourceBuilder.builds).
# A lineage is one file followed through renames (git log -M), its builds in commit order; its
# newest path gives the name. Names and builds are computed again on every run (assemble_catalog).

# bump it when the result of a source changes for the same commits: the stored results are not reused
HISTORY_VERSION = 7  # 7 (2026-11-26): a modern file whose compile equals its committed .hex has its build again (6 gave it none); 6 (2026-11-25): every chialisp compile in its own process, its committed .hex the only build; 5 (2026-11-24): generated hash files, include folders for chialisp-23, the repo's own include files first, Rue projects, other hex names
LANGUAGE_SUFFIXES = {"chialisp": (".clsp", ".clvm"), "chialisp-23": (".clsp",), "rue": (".rue",)}
# the files a chialisp file can include (by name: (include condition_codes.clib))
INCLUDE_SUFFIXES = (".clib", ".clinc", ".clsp", ".clvm")
INCLUDE_RE = re.compile(r'\(\s*include\s+"?([^\s()"]+)"?\s*\)')
IMPORT_RE = re.compile(r'\(\s*import\s+([A-Za-z0-9_.\-]+)')
MOD_RE = re.compile(r'\(\s*mod[\s(]')
# (embed-file NAME bin "x.clsp.hash.bin"): the 32-byte tree hash of another puzzle, which the
# repo's own build writes before compiling (jdid's Makefile); the builder makes it (hash_bins)
EMBED_HASH_RE = re.compile(r'\(\s*embed-file\s+\S+\s+bin\s+"?([^\s()"]+\.hash\.bin)"?\s*\)')
# a chialisp-23 compile, run in its own process (python -c): arguments the file and the output
# the search path: clsp and . (the repo's own layout), then the folders of the included files
# (the repo's own, and other repos' of "include_dirs"), given after the input and output files
COMPILE_23 = "import sys, chialisp; chialisp.compile_clvm(sys.argv[1], sys.argv[2], ['clsp', '.'] + sys.argv[3:])"
# a file of the "chialisp" language is compiled with chia's compiler (clvm_tools_rs) in its own
# process too: so compiles run side by side (--jobs), and a modern dialect (*standard-cl-21* and
# later) gives the same names in every run: the compiler numbers the names it makes with a
# counter of the process (compiler/gensym.rs), and a name can stay in the program (a string in
# an (x ...)). Arguments: the file, the output, the search path; an error: its message on stderr
MODERN_DIALECT_RE = re.compile(r'\*standard-cl-2\d')
COMPILE_CHIALISP = """import sys
from clvm_tools_rs import compile_clvm
try:
    compile_clvm(sys.argv[1], sys.argv[2], sys.argv[3:])
except Exception as exc:
    print(str(exc).strip() or repr(exc), file=sys.stderr)
    sys.exit(1)"""
# a fetch or a clone leaves the blobs bigger than this on the server (puzzles are small)
BLOB_LIMIT = "1m"


# --- the compile jobs ---------------------------------------------------------------------------
# A compile is a job: the files it needs (read from the clone before), compiled in a temporary
# folder by a compiler in its own process. The jobs of a run go to one pool of --jobs threads
# (SourceBuilder.run_pending), so many compilers run at the same time.

def _write_files(root: pathlib.Path, items) -> list:
    """Write the files [(path under root, bytes)]; their folders, in order"""
    dirs = []
    for rel, data in items:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        dirs.append(target.parent)
    return list(dict.fromkeys(dirs))


def _last_line(text: str, default: str) -> str:
    return (text.strip().splitlines() or [default])[-1][:300]


def run_chialisp(items, target_rel: str, text: str) -> dict:
    """A chialisp file compiled with COMPILE_CHIALISP: items, the files it includes; the search
    path its folder, then the folders of items. {"hex"} or {"error"}"""
    with tempfile.TemporaryDirectory() as tmp_dir, tempfile.TemporaryDirectory() as out_dir:
        root = pathlib.Path(tmp_dir)
        dirs = _write_files(root, items)
        target = root / target_rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        out = pathlib.Path(out_dir) / f"{target.name}.hex"
        search = [str(target.parent), *(str(d) for d in dirs)]
        try:
            run = subprocess.run([sys.executable, "-c", COMPILE_CHIALISP, str(target), str(out), *search],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=600)
        except subprocess.TimeoutExpired:
            return {"error": "the compiler ran more than 600 s"}
        if run.returncode < 0:
            return {"error": f"the compiler crashed (signal {-run.returncode})"}
        if run.returncode != 0:
            return {"error": _last_line(run.stderr, "the compiler failed")}
        return {"hex": bytes(Program.fromhex(out.read_text().strip())).hex()}


def run_chialisp23(items, path: str, generated: dict) -> dict:
    """A chialisp-23 file compiled with COMPILE_23 (in its own process: the compiler crashes on
    some old versions): items, the file first, then the files it includes or imports;
    generated, the <x>.hash.bin files written next to it. {"exports": {part: hex}} or {"error"}"""
    with tempfile.TemporaryDirectory() as tmp_dir, tempfile.TemporaryDirectory() as out_dir:
        root = pathlib.Path(tmp_dir)
        dirs = _write_files(root, items)
        other = [str(d.relative_to(root)) for d in dirs if d != root]  # the folders of the included files
        clsp = root / path
        for name, data in generated.items():  # next to the file: "." of the search path when it is at the root
            (clsp.parent / name).write_bytes(data)
        own = lambda: set(clsp.parent.glob(clsp.stem + ".hex")) | set(clsp.parent.glob(clsp.stem + "_*.hex"))
        for old in own():
            old.unlink()
        out = pathlib.Path(out_dir) / "out.hex"
        try:
            run = subprocess.run([sys.executable, "-c", COMPILE_23, path, str(out), *other], cwd=root,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=600)
        except subprocess.TimeoutExpired:
            return {"error": "the compiler ran more than 600 s"}
        if run.returncode < 0:
            return {"error": f"the compiler crashed (signal {-run.returncode})"}
        if run.returncode != 0:
            return {"error": _last_line(run.stderr, "the compiler failed")}
        try:
            exports = {}
            for o in sorted(own()) or [out]:
                hex_text = o.read_text().strip()
                prog = Program.fromhex(hex_text)
                if prog.atom is not None and len(prog.atom) == 32:
                    continue
                exports["" if o.name == "out.hex" else o.name[:-4]] = hex_text
        except Exception as exc:
            return {"error": _last_line(str(exc), repr(exc))}
        return {"exports": exports}


def run_rue(program, file_name: str, code, project) -> tuple:
    """A .rue file compiled with compile_rue: ("hex", hex or None for a library) or ("error", message)"""
    try:
        prog = compile_rue(program, file_name, code, project)
    except ValueError as exc:
        return ("error", str(exc)[:300])
    return ("hex", None if prog is None else bytes(prog).hex())


class GitRepo:
    """A bare clone, with one git cat-file --batch process to read its blobs (cached). Its blobs
    can be read from more threads (a lock): another source reads its include folders"""

    def __init__(self, path: pathlib.Path):
        self.path = path
        self._batch = None
        self._blobs = {}
        self._lock = threading.Lock()

    def run(self, *args, text=True):
        return git_output(self.path, *args, text=text)

    def blob(self, sha: str) -> bytes:
        with self._lock:
            return self._blob(sha)

    def _blob(self, sha: str) -> bytes:
        if sha not in self._blobs:
            if self._batch is None:
                self._batch = subprocess.Popen(["git", "-C", str(self.path), "cat-file", "--batch"],
                                               stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            self._batch.stdin.write(sha.encode() + b"\n")
            self._batch.stdin.flush()
            header = self._batch.stdout.readline().split()
            if not header or header[-1] == b"missing":
                raise KeyError(f"blob {sha} not in {self.path}")
            size = int(header[2])
            data = self._batch.stdout.read(size)
            self._batch.stdout.read(1)  # the newline after the content
            self._blobs[sha] = data
        return self._blobs[sha]

    def text(self, sha: str) -> str:
        return self.blob(sha).decode("utf-8", errors="replace")

    def files(self, commit: str) -> dict:
        """{path: blob} of every file of a commit"""
        out = {}
        for item in self.run("ls-tree", "-r", "-z", commit).split("\0"):
            if item:
                meta, path = item.split("\t", 1)
                kind, sha = meta.split()[1:3]
                if kind == "blob":
                    out[path] = sha
        return out


_clones = {}  # repo name -> GitRepo
_clone_locks = {}  # repo name -> its lock: a clone is fetched once, by the first source that needs it
_clones_lock = threading.Lock()


def clone_of(name: str, url: str) -> GitRepo:
    """The bare clone CACHE_DIR/<name>.git of a repo, every branch and tag: cloned the first
    time, fetched once per run after that (offline, the clone is used as it is)"""
    with _clones_lock:
        lock = _clone_locks.setdefault(name, threading.Lock())
    with lock:
        return _clone_of(name, url)


def _clone_of(name: str, url: str) -> GitRepo:
    if name not in _clones:
        dest = CACHE_DIR / f"{name}.git"
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            print(f"  [git] cloning {url} (whole history) …")
            subprocess.run(["git", "clone", "--quiet", "--bare", f"--filter=blob:limit={BLOB_LIMIT}", url, str(dest)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        else:
            print(f"  [git] fetching {url} …")
            result = subprocess.run(["git", "-C", str(dest), "fetch", "--quiet", "--prune",
                                     f"--filter=blob:limit={BLOB_LIMIT}", url,
                                     "+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*"],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            if result.returncode != 0:
                print(f"  [warn] fetch failed, the clone is used as it is: {result.stderr.strip()[-300:]}",
                      file=sys.stderr)
        _clones[name] = GitRepo(dest)
    return _clones[name]


def source_subdirs(src: dict) -> list:
    """The folders of a source: "subdir" is a folder or a list of them ("" is the repo root)"""
    subdir = src.get("subdir", "")
    return [s.strip("/") for s in (subdir if isinstance(subdir, list) else [subdir])]


def subdir_of(path: str, subdirs: list):
    """The folder of subdirs that holds path (the longest), or None"""
    found = [s for s in subdirs if s == "" or path.startswith(s + "/")]
    return max(found, key=len) if found else None


def relative(path: str, subdir: str) -> str:
    return path[len(subdir) + 1:] if subdir else path


def path_matches(rel: str, pattern: str, whole: bool = False) -> bool:
    """rel is pattern or inside it (whole: rel is pattern); a * in a folder of pattern matches
    any one folder (fnmatch, segment by segment)"""
    import fnmatch
    parts, pats = rel.split("/"), pattern.strip("/").split("/")
    if len(parts) < len(pats) or (whole and len(parts) != len(pats)):
        return False
    return all(fnmatch.fnmatchcase(p, q) for p, q in zip(parts, pats))


def is_unit(src: dict, path: str) -> bool:
    """A file of the source that can be a puzzle: in its folders, with a suffix of its language,
    not excluded, and in "files" when the source has it (exclude and files are relative to the
    folder, a * matches one folder)"""
    if "markdown_puzzles" in src:
        return False
    subdir = subdir_of(path, source_subdirs(src))
    if subdir is None or not path.endswith(LANGUAGE_SUFFIXES[src.get("language", "chialisp")]):
        return False
    rel = relative(path, subdir)
    if any(path_matches(rel, x) for x in src.get("exclude", [])):
        return False
    return "files" not in src or any(path_matches(rel, x, whole=True) for x in src["files"])


def committed_hex_path(src: dict, path: str, part: str = None) -> str:
    """The path of the .hex the repo commits for a puzzle file: <file>.hex next to it, or in
    "compiled_dir" (a folder of the repo; with a *, the first folder under subdir of the file:
    "*/compiled" is contracts/v18/compiled for contracts/v18/puzzles/x.rue). A chialisp-23
    export: <folder>/<export>.hex"""
    folder, file_name = path.rsplit("/", 1) if "/" in path else ("", path)
    if part is not None:
        return f"{folder}/{part}.hex" if folder else f"{part}.hex"
    compiled_dir = src.get("compiled_dir")
    if compiled_dir is None:
        return f"{path}.hex"
    if compiled_dir.endswith("/**"):  # mirrors the folders of subdir
        subdir = subdir_of(path, source_subdirs(src))
        return f"{compiled_dir[:-3]}/{relative(path, subdir)}.hex"
    if "*" in compiled_dir:
        subdir = subdir_of(path, source_subdirs(src))
        first = relative(path, subdir).split("/")[0]
        compiled_dir = compiled_dir.replace("*", first)
        compiled_dir = f"{subdir}/{compiled_dir}" if subdir else compiled_dir
    return f"{compiled_dir}/{file_name}.hex"


def committed_hex_of(src: dict, files: dict, path: str) -> str:
    """committed_hex_path, or when the commit has no file there, the other names repos give it in
    the same folder: <stem>.hex, then <stem>.clvm.hex (x.rue: x.hex, x.clvm.hex)"""
    hex_path = committed_hex_path(src, path)
    if hex_path in files:
        return hex_path
    folder, name = hex_path.rsplit("/", 1) if "/" in hex_path else ("", hex_path)
    stem = name[:-len(".hex")].rsplit(".", 1)[0]
    for other in (f"{stem}.hex", f"{stem}.clvm.hex"):
        candidate = f"{folder}/{other}" if folder else other
        if candidate in files:
            return candidate
    return hex_path


def compiler_versions(language: str) -> str:
    from importlib.metadata import version
    if language == "chialisp-23":
        return f"chialisp {version('chialisp')}"
    if language == "rue":
        return "rue-cli of each commit"
    return f"chia-blockchain {version('chia-blockchain')}, clvm_tools_rs {version('clvm_tools_rs')}"


def _hash(value) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class SourceBuilder:
    """The builds of one state of a source (its files at a commit): {(path, part): [build]},
    build = {"hash", "hex", "compiled_hash", "committed_hex_hash", "hex_path", "error"}.
    The compiled programs are cached between runs in build/<source>_builds.json (git-ignored),
    keyed by the file and the files it includes; Rue in build/rue_compiles/<source>.json (key
    "<blob>|rue-cli <version>", and "|project <hash>" for a module of a Rue project), so a
    version in it is built without the compiler.
    With a pool (a ThreadPoolExecutor), the compiles are jobs: a first pass over the commits
    with collect set only gathers the compiles not in the caches (pending), run_pending runs
    them in the pool, and the second pass finds them all in the caches"""

    def __init__(self, src: dict, repo: GitRepo, pool=None):
        self.src, self.repo, self.pool = src, repo, pool
        self.collect = False
        self.pending = {}  # key -> (cache kind, job function, its arguments)
        self.language = src.get("language", "chialisp")
        self.cache_file = BUILD_DIR / f"{src['name']}_builds.json"
        self.cache = {"compiler": compiler_versions(self.language), "programs": {}}
        if self.cache_file.exists():
            with open(self.cache_file) as f:
                saved = json.load(f)
            if saved.get("compiler") == self.cache["compiler"]:
                self.cache = saved
            else:
                print(f"  compiler changed ({saved.get('compiler')} -> {self.cache['compiler']}): "
                      f"every version is compiled again")
        self.rue_cache_file = RUE_COMPILES_DIR / f"{src['name']}.json"
        self.rue_cache = {"programs": {}}
        if self.language == "rue" and self.rue_cache_file.exists():
            with open(self.rue_cache_file) as f:
                self.rue_cache = json.load(f)
        self.hex_hashes = {}   # blob of a committed .hex -> (puzzle hash, hex) or None
        self.parsed = {}       # blob of a Rue.toml / Cargo.lock -> its content (rue_version_of)
        self.extra = self._extra_includes()  # include files of other repos ("include_dirs")
        self.compiled_count = self.failed = 0
        self._dirty = False

    def _extra_includes(self) -> dict:
        """{file name: [(GitRepo, path, blob)]}: the include files of the "include_dirs" of the
        source: a folder of this repo (it is in every state already) or {"repo", "path"}, a
        folder of another source's repo, at its latest commit"""
        extra = {}
        for entry in self.src.get("include_dirs", []):
            if not isinstance(entry, dict):
                continue
            other = next(s for s in SOURCES if s.get("repo", s["name"]) == entry["repo"])
            repo = clone_of(entry["repo"], other["url"])
            for path, blob in repo.files("HEAD").items():
                if path.startswith(entry["path"].strip("/") + "/") and path.endswith(INCLUDE_SUFFIXES):
                    extra.setdefault(path.rsplit("/", 1)[-1], []).append((repo, path, blob))
        return extra

    def save(self):
        if not self._dirty:
            return
        for path, data, readable in ((self.cache_file, self.cache, False),
                                     (self.rue_cache_file, self.rue_cache, True)):
            if path == self.rue_cache_file and self.language != "rue":
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp_file = path.with_name(path.name + ".tmp")
            with open(tmp_file, "w") as f:
                json.dump(data, f, indent=4 if readable else None, sort_keys=readable)
            os.replace(tmp_file, path)
        self._dirty = False

    # the files a file includes or imports, found by name in the state (and in self.extra)
    def context(self, files: dict, by_name: dict, path: str, text: str) -> list:
        found, todo, seen = {}, [(self.repo, path, text)], {path}
        while todo:
            repo, at, code = todo.pop()
            names = [n.rsplit("/", 1)[-1] for n in INCLUDE_RE.findall(code)]
            if "*standard-cl-23" in code:  # the dialect loads std/prelude.clinc from the include path
                names.append("prelude.clinc")
            candidates = [(self.repo, p, files[p]) for n in names for p in by_name.get(n, [])]
            # another repo's file ("include_dirs") only when the repo has none of that name
            candidates += [c for n in names if not by_name.get(n) for c in self.extra.get(n, [])]
            for module in IMPORT_RE.findall(code):  # chialisp-23: a.b is a/b.clsp (or .clinc, .clib),
                rel = module.replace(".", "/")      # from the repo root or clsp/
                candidates += [(self.repo, p, files[p]) for folder in ("", "clsp/") for suffix in (".clsp", ".clinc", ".clib")
                               if (p := f"{folder}{rel}{suffix}") in files]
            for repo, p, blob in candidates:
                key = (str(repo.path), p)
                if key in seen:
                    continue
                seen.add(key)
                found[key] = (repo, p, blob)
                todo.append((repo, p, repo.text(blob)))
        return sorted(found.values(), key=lambda c: (str(c[0].path), c[1]))

    def committed(self, files: dict, hex_path: str):
        """(puzzle hash, hex) of the .hex committed at hex_path, None if there is none or it is
        not a program"""
        blob = files.get(hex_path)
        if blob is None:
            return None
        if blob not in self.hex_hashes:
            try:
                hex_text = self.repo.text(blob).strip()
                self.hex_hashes[blob] = (str(Program.fromhex(hex_text).get_tree_hash()), hex_text)
            except Exception:
                self.hex_hashes[blob] = None
        return self.hex_hashes[blob]

    @staticmethod
    def builds(compiled, error, committed, hex_path, modern=False):
        """The builds of a file: the compiled program, and the committed .hex when it is
        another program (or when the file does not compile). modern: a file in a modern dialect
        (chialisp-23, or *standard-cl-2x* in a chialisp source), whose compile is not
        reproducible (the optimizer of the dialect tries the functions in a random order: two
        runs can give two programs): with a committed .hex, it is the only build, and
        compiled_hash only shows the difference"""
        compiled_hash = str(Program.fromhex(compiled).get_tree_hash()) if compiled else None
        committed_hash = committed[0] if committed else None
        fields = {"compiled_hash": compiled_hash, "committed_hex_hash": committed_hash,
                  "hex_path": hex_path if committed else None, "error": error}
        out = []
        if compiled and not (modern and committed):
            out.append({"hash": compiled_hash, "hex": compiled, **fields})
        if committed and (modern or committed_hash != compiled_hash):
            out.append({"hash": committed_hash, "hex": committed[1], **fields})
        return out

    def _items(self, items) -> list:
        """The files [(GitRepo, path, blob)] of a job, as [(path under its folder, bytes)]
        (another repo's under _<name>/)"""
        return [(p if repo is self.repo else f"_{repo.path.name}/{p}", repo.blob(blob)) for repo, p, blob in items]

    def _compile(self, kind: str, key: str, job, *args):
        """Run a compile job now, or (collect) keep it for run_pending and return None"""
        if self.collect:
            self.pending.setdefault(key, (kind, job, args))
            return None
        out = job(*args)
        self._store(kind, key, out)
        return out

    def _store(self, kind: str, key: str, out):
        """Keep the result of a job in its cache: "programs" ({"hex"}, {"exports"} or
        {"error"}) or "rue" (("hex", hex or None) or ("error", message))"""
        if kind == "rue":
            if out[0] == "error":
                self.cache["programs"][key] = {"error": out[1]}
            else:
                self.rue_cache["programs"][key] = out[1]
        else:
            self.cache["programs"][key] = out
        failed = out[0] == "error" if kind == "rue" else "error" in out
        if failed:
            self.failed += 1
        else:
            self.compiled_count += 1
        self._dirty = True

    def run_pending(self):
        """Run the jobs gathered by the first pass in the pool, saving the caches as they come"""
        if not self.pending:
            return
        start = time.time()
        futures = {self.pool.submit(job, *args): (kind, key) for key, (kind, job, args) in self.pending.items()}
        self.pending = {}
        for done, future in enumerate(as_completed(futures), 1):
            kind, key = futures[future]
            self._store(kind, key, future.result())
            if done % 200 == 0:
                self.save()  # an interrupted run keeps what it compiled
        self.save()
        print(f"  {len(futures)} compiles in {time.time() - start:.0f} s")

    def build_chialisp(self, files, by_name, path, code_text=None, name=None):
        """A chialisp file (or, with code_text, a markdown code block named name): its builds"""
        text = code_text if code_text is not None else self.repo.text(files[path])
        if code_text is None and not MOD_RE.search(text):
            return []  # an include file (only constants and functions), not a puzzle
        ctx = self.context(files, by_name, path, text)
        modern = bool(MODERN_DIALECT_RE.search(text))
        # "cm": a modern dialect, its results of before 2026-11-25 (one process for every compile) not reused
        key = "|".join(["cm" if modern else "c", _hash(text), _hash([(str(r.path.name), p, b) for r, p, b in ctx])])
        result = self.cache["programs"].get(key)
        if result is None:
            result = self._compile("programs", key, run_chialisp, self._items(ctx),
                                   path if code_text is None else f"{name}.clsp", text)
            if result is None:
                return []  # gathered for run_pending
        if code_text is not None:
            return self.builds(result.get("hex"), result.get("error"), None, None)
        hex_path = committed_hex_of(self.src, files, path)
        return self.builds(result.get("hex"), result.get("error"), self.committed(files, hex_path), hex_path, modern)

    def hash_bins(self, files, by_name, texts, stack=frozenset()) -> dict:
        """{file name: 32 bytes} for each "<x>.hash.bin" embedded by these texts (EMBED_HASH_RE):
        the file when the repo commits it, else the tree hash of <x>.hex when the repo commits
        it, else of <x> compiled (it may embed others: stack holds the files being compiled, a
        cycle gives nothing). A hash that can not be made is left out: the compiler then says
        which file it misses"""
        out = {}
        names = {}  # file name -> its paths, every file of the state (by_name has only the include files)
        for p in files:
            names.setdefault(p.rsplit("/", 1)[-1], []).append(p)
        for name in dict.fromkeys(n.rsplit("/", 1)[-1] for t in texts for n in EMBED_HASH_RE.findall(t)):
            base = name[:-len(".hash.bin")]
            if names.get(name):
                out[name] = self.repo.blob(files[names[name][0]])
            elif names.get(base + ".hex"):
                committed = self.committed(files, names[base + ".hex"][0])
                if committed:
                    out[name] = bytes.fromhex(committed[0])
            elif names.get(base) and names[base][0] not in stack:
                built = self.build_chialisp23(files, by_name, names[base][0], stack | {names[base][0]})
                compiled = [b["compiled_hash"] for b in built.get(None, []) if b.get("compiled_hash")]
                if compiled:
                    out[name] = bytes.fromhex(compiled[0])
        return out

    def build_chialisp23(self, files, by_name, path, stack=frozenset()):
        """A chialisp-23 file: {part: builds}, part None for a classic file, else the export (its
        .hex file name). The exports that are only a hash (32 bytes) are skipped. stack: the
        files being compiled for an embedded hash (hash_bins)"""
        text = self.repo.text(files[path])
        ctx = self.context(files, by_name, path, text)
        texts = [text] + [r.text(b) for r, p, b in ctx]
        generated = self.hash_bins(files, by_name, texts, stack | {path})
        key = "|".join(["c23", files[path], _hash([(str(r.path.name), p, b) for r, p, b in ctx])]
                       + ([_hash(sorted((n, v.hex()) for n, v in generated.items()))] if generated else []))
        result = self.cache["programs"].get(key)
        if result is None:
            if self.collect and any(EMBED_HASH_RE.search(t) for t in texts):
                return {}  # its hash files need other compiles: compiled in the second pass
            result = self._compile("programs", key, run_chialisp23,
                                   self._items([(self.repo, path, files[path]), *ctx]), path, generated)
            if result is None:
                return {}  # gathered for run_pending
        folder = path.rsplit("/", 1)[0] if "/" in path else ""
        stem = path.rsplit("/", 1)[-1][:-len(".clsp")]
        parts = dict(result.get("exports", {}))
        # a committed export the compiler did not give (or a file that does not compile)
        for p in files:
            if (p.rsplit("/", 1)[0] if "/" in p else "") == folder and p.endswith(".hex"):
                file_stem = p.rsplit("/", 1)[-1][:-4]
                if file_stem.startswith(stem + "_") and file_stem not in parts:
                    parts.setdefault(file_stem, None)
        out = {}
        for part, compiled in parts.items():
            name = part or None
            hex_path = committed_hex_path(self.src, path, part or stem)
            committed = self.committed(files, hex_path)
            if committed and len(bytes.fromhex(committed[1])) == 33 and committed[1].startswith("a0"):
                committed = None  # an <export>_hash.hex
            builds = self.builds(compiled, result.get("error"), committed, hex_path, modern=True)
            if builds:
                out[name] = builds
        return out

    def build_rue(self, files, path):
        """A .rue file: its builds (compiled with the rue-cli version the commit pins, and the
        committed hex); a library (no main) and no committed hex: none"""
        subdir = subdir_of(path, source_subdirs(self.src))
        version = rue_version_of(self.repo.path, files, subdir, self.parsed)
        hex_path = committed_hex_of(self.src, files, path)
        committed = self.committed(files, hex_path)
        compiled, error = None, None
        root = rue_project_root(self.repo.path, files, subdir, self.parsed) if version else None
        project = None
        if root is not None:  # a module of a project: compiled with the project's files of this commit
            inside = lambda p: root == "" or p.startswith(root + "/")
            project = {(p[len(root) + 1:] if root else p): b for p, b in files.items()
                       if inside(p) and (p.endswith(".rue") or p == (f"{root}/Rue.toml" if root else "Rue.toml"))}
        if version:
            key = (f"{files[path]}|rue-cli {version}"
                   + (f"|project {_hash(sorted(project.items()))}" if project is not None else ""))
            if key in self.rue_cache["programs"]:
                compiled = self.rue_cache["programs"][key]
                if compiled is None and committed is None:
                    return []  # a library
            elif key in self.cache["programs"]:
                error = self.cache["programs"][key].get("error")
            else:
                program = rue_compiler(version)
                if program is None:
                    error = f"rue-cli {version} not available"
                else:
                    if project is None:
                        args = (program, path.rsplit("/", 1)[-1], self.repo.blob(files[path]), None)
                    else:
                        args = (program, path[len(root) + 1:] if root else path, None,
                                {rel: self.repo.blob(b) for rel, b in project.items()})
                    out = self._compile("rue", key, run_rue, *args)
                    if out is None:
                        return []  # gathered for run_pending
                    if out[0] == "error":
                        error = out[1]
                    else:
                        compiled = out[1]
                        if compiled is None and committed is None:
                            return []  # a library
        else:
            error = "the commit pins no rue-cli version"
        if compiled is None and committed is None:
            return []
        return self.builds(compiled, error, committed, hex_path)


def lineage_name_parts(src: dict, newest_path: str, part) -> tuple:
    """(folders, short_name) of a lineage, the parts of its catalog name
    --<source>-<folders>-<short_name>: the folders of its newest path under the source's subdir
    and the file stem (the export or section for a file of several puzzles); a markdown puzzle:
    no folders and its name in markdown_puzzles. Kept apart in the entry because a file stem may
    have a - (genesis-by-coin-id-with-0): the name alone does not say where the folders end"""
    markdown = src.get("markdown_puzzles")
    if markdown:
        m = next(m for m in markdown if m["file"] == newest_path and m["section"] == part)
        return [], m["name"]
    subdir = subdir_of(newest_path, source_subdirs(src)) or ""
    *folders, file_name = relative(newest_path, subdir).split("/")
    return folders, part or file_name.rsplit(".", 1)[0]


def name_parts_of_name(name: str) -> tuple:
    """(folders, short_name) read from a catalog name, split at every -: a hardcoded puzzle
    (its name in puzzle_sources.json writes folders with -: mips-index_wrapper), or an entry
    kept from an old run without the fields"""
    *folders, short_name = name.lstrip("-").split("-")[1:]
    return folders, short_name


def source_history(src: dict, pool=None) -> dict:
    """Every build of a source in the whole history of its repo:
    {"refs", "key", "lineages": [{"name", "newest_path", "part", "paths", "last_index",
    "builds": [{"hash", "path", "first_index", "commit", "date", "last_index", "compiled_hash",
    "committed_hex_hash", "hex_path"}]}], "programs": {hash: hex}, "texts": {hash: source},
    "stats"}. Stored in build/<source>.json (git-ignored) and reused while the repo's refs, the
    source and HISTORY_VERSION do not change. pool: the compiles run there (SourceBuilder)"""
    repo = clone_of(src.get("repo", src["name"]), src["url"])
    language = src.get("language", "chialisp")
    refs = _hash(repo.run("for-each-ref", "--format=%(objectname) %(refname)"))
    key = _hash([src, HISTORY_VERSION, compiler_versions(language)])
    result_file = BUILD_DIR / f"{src['name']}.json"
    if result_file.exists():
        with open(result_file) as f:
            stored = json.load(f)
        if stored.get("refs") == refs and stored.get("key") == key:
            print(f"  nothing changed since the last run: {len(stored['lineages'])} files reused")
            return stored

    builder = SourceBuilder(src, repo, pool)
    markdown = src.get("markdown_puzzles")
    subdirs = source_subdirs(src)
    if markdown:
        pathspecs = [m["file"] for m in markdown]
    else:
        pathspecs = [s or "." for s in subdirs] + [":(glob)**/*.clib", ":(glob)**/*.clinc"]
        if language == "rue":
            pathspecs += [f":(glob)**/{name}" for name in RUE_VERSION_FILES]
            compiled_dir = src.get("compiled_dir")
            if compiled_dir and "*" not in compiled_dir:
                pathspecs.append(compiled_dir)
    # a file renamed into the source's folders is part of the source before the move too (a repo
    # that moved its puzzles: chia_puzzles/puzzles/ -> puzzles/, tibet clvm/x.clvm -> clsp/x.clsp)
    renames = []
    moved_in = set()  # the paths outside the folders of files renamed into them
    if not markdown:
        suffixes = LANGUAGE_SUFFIXES[language]
        log = repo.run("log", "--all", "-M", "--diff-filter=R", "--name-status", "--format=", "--",
                       *[f":(glob)**/*{suffix}" for suffix in suffixes])
        renames = [f[1:] for f in (line.split("\t") for line in log.splitlines())
                   if len(f) == 3 and f[0].startswith("R")]
        grew = True
        while grew:  # a chain of moves: a -> b -> c, c in the folders
            grew = False
            for old, new in renames:
                if old not in moved_in and not is_unit(src, old) and (is_unit(src, new) or new in moved_in):
                    moved_in.add(old)
                    grew = True
        if moved_in:
            pathspecs += sorted({p.rsplit("/", 1)[0] if "/" in p else p for p in moved_in})
            print(f"  {len(moved_in)} files moved into the folders, read before the move too")
    unit = lambda p: p in moved_in or is_unit(src, p)
    commits = [line.split() for line in
               repo.run("log", "--all", "--reverse", "--date-order", "--format=%H %as", "--", *pathspecs).splitlines()]
    print(f"  {len(commits)} commits")
    md_files = {m["file"] for m in markdown or []}
    fixed_compiled = src.get("compiled_dir") if "*" not in src.get("compiled_dir", "*") else None

    def wanted(path):
        """The files a build can need: the puzzle files and their .hex in the source's folders
        (or compiled_dir), the include files anywhere, the files that pin the Rue version"""
        if path in md_files or path.endswith((".clib", ".clinc")):
            return True
        if language == "rue" and path.rsplit("/", 1)[-1] in RUE_VERSION_FILES:
            return True
        inside = subdir_of(path, subdirs) is not None or path in moved_in or path[:-4] in moved_in
        if path.endswith(".hex"):
            return inside or (fixed_compiled is not None and path.startswith(fixed_compiled.strip("/") + "/"))
        # a file that can be included anywhere (condition_codes.clvm in include/); the builds
        # are only of the files in the folders (is_unit)
        return path.endswith(LANGUAGE_SUFFIXES[language] + INCLUDE_SUFFIXES)

    states = {}      # the wanted files of a commit -> {(path, part): [build]}
    first = {}       # (path, part, hash) -> (index, commit, date)
    last = {}        # (path, part, hash) -> index
    info = {}        # (path, part, hash) -> the build
    path_first = {}  # (path, part) -> the first commit index that has a build of it
    path_last = {}   # (path, part) -> the last commit index that has a build of it
    texts = {}       # hash -> blob of its source (path, blob, repo) at its first build
    programs = {}
    def build_state(files):
        """{(path, part): [build]} of the wanted files of a commit"""
        by_name = {}
        for p in files:
            if p.endswith(INCLUDE_SUFFIXES):
                by_name.setdefault(p.rsplit("/", 1)[-1], []).append(p)
        result = {}
        if markdown:
            for m in markdown:
                if m["file"] not in files:
                    continue
                try:
                    code = markdown_code_block(repo.text(files[m["file"]]), m["section"], m["file"])
                except ValueError:
                    continue
                builds = builder.build_chialisp(files, by_name, m["file"], code, m["name"])
                for b in builds:
                    b["text"] = code
                if builds:
                    result[(m["file"], m["section"])] = builds
        else:
            for p in files:
                if not unit(p):
                    continue
                if language == "chialisp":
                    builds = builder.build_chialisp(files, by_name, p)
                    if builds:
                        result[(p, None)] = builds
                elif language == "rue":
                    builds = builder.build_rue(files, p)
                    if builds:
                        result[(p, None)] = builds
                else:
                    for part, builds in builder.build_chialisp23(files, by_name, p).items():
                        result[(p, part)] = builds
                for builds in [result.get((p, None))] + [v for (q, _), v in result.items() if q == p]:
                    for b in builds or []:
                        b.setdefault("text_blob", files[p])
        return result

    if pool is not None:  # the first pass: the compiles not in the caches, run in the pool
        builder.collect = True
        seen = set()
        for sha, day in commits:
            files = {p: b for p, b in repo.files(sha).items() if wanted(p)}
            state = tuple(sorted(files.items()))
            if state not in seen:
                seen.add(state)
                build_state(files)
        builder.collect = False
        builder.run_pending()
    for index, (sha, day) in enumerate(commits):
        files = {p: b for p, b in repo.files(sha).items() if wanted(p)}
        state = tuple(sorted(files.items()))
        if state not in states:
            states[state] = build_state(files)
            builder.save()  # an interrupted run keeps what it compiled
        for (path, part), builds in states[state].items():
            path_first.setdefault((path, part), index)
            path_last[(path, part)] = index
            for b in builds:
                k = (path, part, b["hash"])
                first.setdefault(k, (index, sha, day))
                last[k] = index
                info.setdefault(k, b)
                programs.setdefault(b["hash"], b["hex"])
                if b["hash"] not in texts:
                    texts[b["hash"]] = b.get("text") if "text" in b else repo.text(b["text_blob"])
    builder.save()

    # lineages: the paths joined by the renames, a chialisp-23 export of a file is its own lineage.
    # A rename joins two paths only when their lives do not overlap: a file renamed and then
    # made again under the old name (tibet's router.clsp -> v2r_router.clsp, then a new
    # router.clsp) gives two files that exist side by side, two lineages
    parent = {}
    life = {}  # path -> (first, last) commit index with a build of it, any part
    for (path, part), first_index in path_first.items():
        a, b = life.get(path, (first_index, path_last[(path, part)]))
        life[path] = (min(a, first_index), max(b, path_last[(path, part)]))

    def find(p):
        while parent.get(p, p) != p:
            p = parent[p]
        return p

    for old_path, new_path in renames:
        if old_path in life and new_path in life:
            if life[old_path][1] >= life[new_path][0]:
                continue  # the old path still has builds after the new one started
            a, b = find(old_path), find(new_path)
            if a != b:
                parent[a] = b
    groups = {}
    for (path, part) in path_last:
        groups.setdefault((find(path), part), []).append(path)
    lineages = []
    for (root, part), paths in groups.items():
        # the newest path in the folders (a path moved in names the lineage from its new place)
        inside = [p for p in paths if subdir_of(p, subdirs) is not None] or paths
        newest = max(inside, key=lambda p: path_last[(p, part)])
        folders, short_name = lineage_name_parts(src, newest, part)
        name = "-".join([f"--{src['name']}", *folders, short_name])
        by_hash = {}
        for (path, p, h), (idx, sha, day) in first.items():
            if p != part or path not in paths:
                continue
            b = info[(path, p, h)]
            item = by_hash.get(h)
            if item is None or idx < item["first_index"]:
                by_hash[h] = {"hash": h, "path": path, "first_index": idx, "commit": sha, "date": day,
                              "last_index": max(last[(q, p, h)] for q in paths if (q, p, h) in last),
                              "compiled_hash": b["compiled_hash"], "committed_hex_hash": b["committed_hex_hash"],
                              "hex_path": b["hex_path"]}
        builds = sorted(by_hash.values(), key=lambda b: b["first_index"])
        lineages.append({"name": name, "newest_path": newest, "part": part, "paths": sorted(paths),
                         "last_index": max(path_last[(p, part)] for p in paths), "builds": builds})
    lineages.sort(key=lambda lin: lin["name"])
    differ = sum(1 for lin in lineages for b in lin["builds"]
                 if b["compiled_hash"] and b["committed_hex_hash"] and b["compiled_hash"] != b["committed_hex_hash"])
    stats = {"commits": len(commits), "lineages": len(lineages), "builds": sum(len(l["builds"]) for l in lineages),
             "compiled": builder.compiled_count, "compile errors": builder.failed,
             "compiled and committed hex differ": differ}
    print("  " + ", ".join(f"{k} {v}" for k, v in stats.items()))
    result = {"refs": refs, "key": key, "lineages": lineages, "programs": programs, "texts": texts, "stats": stats}
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    tmp_file = result_file.with_name(result_file.name + ".tmp")
    with open(tmp_file, "w") as f:
        json.dump(result, f)
    os.replace(tmp_file, result_file)
    return result


# --- the catalog from the builds ----------------------------------------------------------------

# the fields of an entry set by hand (or copied from a previous build): kept by puzzle hash
# fields an entry of the last run may have that the catalog does not write any more: the hand
# fields (now in PUZZLE_OVERRIDES_FILE) and the mark of a copied one
OLD_FIELDS = OVERRIDE_FIELDS + ("fields_from",)


def source_item(src: dict, lineage: dict, build: dict) -> dict:
    """The "sources" item of a build: where it is (the first commit that has it) and how it was
    found. Every entry has "sources": one item for each place that builds the puzzle hash:
      "name" (the catalog name of its lineage there: the entry's own name, or the one it would
      have without the other places), "source" (the name of the source: its project, unless
      the projects of catalog/overrides/taxonomy_overrides.json group it with others), "repo", "commit", "path",
      "language"
      ("markdown" for a code block of a CHIP)
      optional: "export" (a chialisp-23 export), "section" (the heading of a markdown puzzle),
      "compiled_hash" (the hash of the file compiled here), "committed_hex_hash" (of the .hex the
      repo committed, at "compiled": its path)"""
    item = {"name": lineage["name"], "source": src["name"], "repo": src["url"], "commit": build["commit"], "path": build["path"],
            "language": "markdown" if src.get("markdown_puzzles") else src.get("language", "chialisp")}
    if lineage["part"] is not None:
        item["section" if src.get("markdown_puzzles") else "export"] = lineage["part"]
    for field in ("compiled_hash", "committed_hex_hash"):
        if build[field]:
            item[field] = build[field]
    if build["hex_path"]:
        item["compiled"] = build["hex_path"]
    return item


def assemble_catalog(results: list, hardcoded: dict, old: dict, sources: list = None):
    """The catalog from the builds of every source (results, in SOURCES order), the hardcoded
    puzzles and the catalog of the last run (old, for the puzzle overrides). The name of a puzzle hash
    built in more places: inside one project, the lineage seen last (its newest name); across
    projects, the highest "name_priority", then the project where the hash appeared first
    (author date), then the first in SOURCES. Each entry has "build": {"date", "commit", "n",
    "of", "current"} in the lineage of its name (current: in its lineage's last commit).
    sources: the sources of results (default SOURCES). Returns (catalog, report)"""
    places = {}
    for si, (src, res) in enumerate(zip(sources or SOURCES, results)):
        for lineage in res["lineages"]:
            for build in lineage["builds"]:
                places.setdefault(build["hash"], []).append((si, src, res, lineage, build))
    catalog, lineage_of, duplicates = {}, {}, []
    for puzzle_hash, found in places.items():
        best = {}  # project -> its place with the newest name: where the hash was seen last (a
        for place in found:  # file copied to a new name keeps its builds of before in the old one)
            seen = lambda p: (p[4]["last_index"], p[3]["last_index"])
            if place[0] not in best or seen(place) > seen(best[place[0]]):
                best[place[0]] = place
        first_day = {si: min(p[4]["date"] for p in found if p[0] == si) for si in best}
        ranked = sorted(best.values(), key=lambda p: (-p[1].get("name_priority", 0), first_day[p[0]], p[0]))
        si, src, res, lineage, build = ranked[0]
        n = [b["hash"] for b in lineage["builds"]].index(puzzle_hash) + 1
        folders, short_name = lineage_name_parts(src, lineage["newest_path"], lineage["part"])
        entry = {"file_name": lineage["newest_path"].rsplit("/", 1)[-1], "name": lineage["name"],
                 "short_name": short_name, "folders": folders, "puzzle_hash": puzzle_hash,
                 "build": {"date": build["date"], "commit": build["commit"], "n": n, "of": len(lineage["builds"]),
                           "current": build["last_index"] == lineage["last_index"]}}
        if not src.get("hashes_only"):
            prog = Program.fromhex(res["programs"][puzzle_hash])
            bytecode = prog.to_json_dict()
            # the text of the last run when the program is the same (disassembling is the slow part)
            previous = old.get(puzzle_hash, {})
            text = previous.get("bytecode_disassembled") if previous.get("bytecode") == bytecode else None
            entry.update({"bytecode": bytecode, "bytecode_disassembled": text if text is not None else bu_disassemble(prog),
                          "clvm": res["texts"].get(puzzle_hash)})
        entry["sources"] = [source_item(p[1], p[3], p[4]) for p in sorted(found, key=lambda p: (p[0], p[4]["date"]))]
        catalog[puzzle_hash] = entry
        lineage_of[puzzle_hash] = lineage
        if len(best) > 1:
            others = [p[1]["name"] for p in ranked[1:]]
            if src.get("name_priority", 0) > ranked[1][1].get("name_priority", 0):
                why = f"name_priority {src.get('name_priority', 0)}"
            elif first_day[si] < first_day[ranked[1][0]]:
                why = f"first in {src['name']} ({first_day[si]})"
            else:
                why = f"same day ({first_day[si]}): first in the sources list"
            duplicates.append((entry["name"], others, why))
    for puzzle_hash, entry in hardcoded.items():  # a hardcoded puzzle keeps its name
        if puzzle_hash in catalog:
            entry = dict(entry, sources=catalog[puzzle_hash]["sources"] + entry["sources"])
            lineage_of.pop(puzzle_hash)
        catalog[puzzle_hash] = entry

    kept = [entry["name"] for puzzle_hash, entry in old.items() if puzzle_hash not in catalog]
    for puzzle_hash, entry in old.items():
        if puzzle_hash not in catalog:  # kept as it was, without the fields of older formats
            entry = {k: v for k, v in entry.items() if k not in OLD_FIELDS}
            if "short_name" not in entry:  # written before the field: split its name
                entry["folders"], entry["short_name"] = name_parts_of_name(entry["name"])
            entry["sources"] = [{("source" if k == "project" else k): v for k, v in s.items()}
                                for s in entry.get("sources", [])]
            catalog[puzzle_hash] = entry
    renamed = {h: (old[h]["name"], e["name"]) for h, e in catalog.items() if h in old and old[h]["name"] != e["name"]}
    added = [e["name"] for h, e in catalog.items() if h not in old]
    return catalog, {"duplicates": duplicates, "kept": kept, "renamed": renamed, "added": added,
                     "lineages": [lin for res in results for lin in res["lineages"]]}


def print_report(results, catalog, report, sources=None):
    print("\n=== catalog ===")
    for src, res in zip(sources or SOURCES, results):
        stats = res["stats"]
        print(f"  {src['name']:28} {stats['lineages']:5} files {stats['builds']:6} builds"
              + (f", {stats['compiled and committed hex differ']} compiled != committed hex"
                 if stats["compiled and committed hex differ"] else "")
              + (f", {stats['compile errors']} compile errors" if stats["compile errors"] else ""))
    print(f"  {len(catalog)} puzzles: {len(report['added'])} new, {len(report['renamed'])} renamed, "
          f"{len(report['kept'])} kept (no source builds them)")
    if report["duplicates"]:
        print(f"\n=== built by more than one project ({len(report['duplicates'])}): the name chosen ===")
        for name, others, why in sorted(report["duplicates"]):
            print(f"  {name}  (also {', '.join(others)}; {why})")
    if report["kept"]:
        print(f"\n=== kept: no source builds them ({len(report['kept'])}) ===")
        for name in sorted(report["kept"]):
            print(f"  {name}")
    for title, lines in puzzle_overrides_report(catalog, read_puzzle_overrides(), report["renamed"]):
        print(f"\n=== {title} ({len(lines)}) ===")
        for line in lines:
            print(f"  {line}")


def read_puzzle_overrides(path=PUZZLE_OVERRIDES_FILE) -> dict:
    """catalog/overrides/puzzle_overrides.json: {"lineages": {catalog name: entry}, "puzzles": {puzzle
    hash: entry}} (both empty without it)"""
    hand = {}
    if pathlib.Path(path).exists():
        with open(path, "r") as f:
            hand = json.load(f)
    return {"lineages": hand.get("lineages", {}), "puzzles": hand.get("puzzles", {})}


def puzzle_overrides_by_hash(catalog: dict, hand: dict) -> dict:
    """The puzzle overrides of each catalog puzzle, as roto merges them (CONFtiller.puzzle_overrides_by_hash):
    the lineage entry of its catalog name, then its puzzle hash entry on top"""
    fields_of = lambda entry: {k: v for k, v in entry.items() if k not in OVERRIDE_ENTRY_NOTES}
    out = {}
    for puzzle_hash, entry in catalog.items():
        fields = fields_of(hand["lineages"].get(entry.get("name"), {}))
        fields.update(fields_of(hand["puzzles"].get(puzzle_hash, {})))
        if fields:
            out[puzzle_hash] = fields
    return out


def puzzle_overrides_report(catalog: dict, hand: dict, renamed: dict) -> list:
    """What a person checks in catalog/overrides/puzzle_overrides.json after a run, as (title, lines):
    - the lineages with more builds than their entry's builds_seen: the new builds got the
      lineage's fields without anyone reading them (read the new code; the fields fit: set
      builds_seen; one build differs: add a "puzzles" entry for it);
    - the inner_arg of a lineage whose curried argument at that position has another name in
      some build (mod_parameters: chialisp with a (mod ...) only);
    - the puzzle hashes whose catalog name changed (renamed: hash -> (old, new)) from or to a
      lineage with an entry: their puzzle overrides come from another lineage now, or none;
    - the lineage entries no catalog puzzle has the name of, the puzzle hash entries the
      catalog does not have, and those whose "name" is not the catalog name any more;
    - how many entries have no "checked" date, by who wrote them"""
    lineages, puzzles = hand["lineages"], hand["puzzles"]
    by_name = {}
    for puzzle_hash, entry in catalog.items():
        by_name.setdefault(entry["name"], []).append(puzzle_hash)
    build_order = lambda h: (catalog[h].get("build", {}).get("date", ""), catalog[h].get("build", {}).get("n", 0), h)
    new_builds, inner_args = [], []
    for name, entry in sorted(lineages.items()):
        hashes = sorted(by_name.get(name, []), key=build_order)
        seen = entry.get("builds_seen", 0)
        if len(hashes) > seen:
            for h in hashes[seen:]:
                new_builds.append(f"{name}: {len(hashes)} builds, the entry has seen {seen}: "
                                  f"{catalog[h].get('build', {}).get('date', '?')} {h}")
        elif len(hashes) < seen:
            new_builds.append(f"{name}: {len(hashes)} builds, fewer than builds_seen {seen}")
    merged = puzzle_overrides_by_hash(catalog, hand)
    for name, hashes in sorted(by_name.items()):
        at = {}
        for h in hashes:
            position = merged.get(h, {}).get("inner_arg")
            params = mod_parameters(catalog[h].get("clvm")) if position else None
            if params is not None:
                at[h] = params[position - 1] if len(params) >= position else "(no such argument)"
        if len(set(at.values())) > 1:
            for h in sorted(at, key=build_order):
                inner_args.append(f"{name} {catalog[h].get('build', {}).get('date', '?')} {h}: "
                                  f"inner_arg {merged[h]['inner_arg']} is {at[h]}")
    moved = []
    for h, (old_name, new_name) in sorted(renamed.items()):
        if old_name in lineages or new_name in lineages:
            moved.append(f"{h}: {old_name} -> {new_name}: fields "
                         f"{puzzle_overrides_by_hash({h: {'name': old_name}}, hand).get(h, {})} -> {merged.get(h, {})}")
    no_lineage = [name for name in sorted(lineages) if name not in by_name]
    missing = [f"{fields.get('name')} {h}" for h, fields in puzzles.items() if h not in catalog]
    renamed_entries = [f"{fields.get('name')} -> {catalog[h]['name']} {h}" for h, fields in puzzles.items()
                       if h in catalog and fields.get("name") != catalog[h]["name"]]
    unchecked = {}
    for fields in list(lineages.values()) + list(puzzles.values()):
        if not fields.get("checked"):
            by = fields.get("by", "unknown")
            unchecked[by] = unchecked.get(by, 0) + 1
    not_checked = [f"{n} by {by}" for by, n in sorted(unchecked.items(), key=lambda kv: -kv[1])]
    return [(title, lines) for title, lines in (
        ("to check: builds of a lineage with puzzle overrides newer than its builds_seen (puzzle_overrides.json)", new_builds),
        ("to check: inner_arg names another curried argument in some builds", inner_args),
        ("puzzle hashes whose puzzle overrides changed lineage (their catalog name changed)", moved),
        ("lineage puzzle overrides of a name the catalog does not have", no_lineage),
        ("puzzle overrides of a puzzle hash the catalog does not have", missing),
        ("puzzle overrides whose name changed: update it in puzzle_overrides.json", renamed_entries),
        (f"override entries no person has checked yet (of {len(lineages) + len(puzzles)})", not_checked)) if lines]


# --- the steps of a run ------------------------------------------------------------------------

class _ThreadOutput:
    """sys.stdout and sys.stderr while sources are built side by side: what a thread prints
    goes to its buffer when it has one (shown when its sources are done), else to the terminal"""
    local = threading.local()

    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        buffer = getattr(self.local, "buffer", None)
        return buffer.append(text) if buffer is not None else self.stream.write(text)

    def flush(self):
        self.stream.flush()


def build_sources(sources: list, jobs: int) -> dict:
    """Fetch and build the sources (source_history): {name: result}. jobs > 1: the sources of
    different repos are built side by side (a thread per repo: the sources of one repo share its
    clone and run one after the other) and every compile is a job of one pool of jobs threads;
    each repo's output is printed when its sources are done"""
    def build(group, pool):
        out = {}
        for src in group:
            print(f"\n=== {src['name']} ===")
            start = time.time()
            out[src["name"]] = source_history(src, pool)
            print(f"  {time.time() - start:.0f} s")
        return out

    if jobs <= 1:
        return build(sources, None)
    groups = {}
    for src in sources:
        groups.setdefault(src.get("repo", src["name"]), []).append(src)
    results = {}
    stdout, stderr = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = _ThreadOutput(stdout), _ThreadOutput(stderr)

    def build_group(group, pool):
        _ThreadOutput.local.buffer = []
        try:
            return build(group, pool), _ThreadOutput.local.buffer
        except Exception:
            import traceback
            _ThreadOutput.local.buffer.append(traceback.format_exc())
            return None, _ThreadOutput.local.buffer
        finally:
            _ThreadOutput.local.buffer = None

    failed = []
    try:
        with ThreadPoolExecutor(jobs) as pool, ThreadPoolExecutor(min(jobs, len(groups))) as group_pool:
            futures = {group_pool.submit(build_group, group, pool): name for name, group in groups.items()}
            for future in as_completed(futures):
                out, printed = future.result()
                stdout.write("".join(printed))
                stdout.flush()
                if out is None:
                    failed.append(futures[future])
                else:
                    results.update(out)
    finally:
        sys.stdout, sys.stderr = stdout, stderr
    if failed:
        raise SystemExit(f"the build of {', '.join(failed)} failed (see above)")
    return results


def _stored_head(result_file: pathlib.Path) -> dict:
    """The "refs" and "key" of a stored build, read from the start of the file (they come first;
    a build file can be tens of MB)"""
    with open(result_file) as f:
        head = f.read(400)
    return {k: v for k, v in re.findall(r'"(refs|key)": "([0-9a-f]+)"', head)}


def _clone_refs(repo: str) -> dict:
    """{ref: sha} of the branches and tags of the local clone of a repo, None when there is none"""
    dest = CACHE_DIR / f"{repo}.git"
    if not dest.exists():
        return None
    out = subprocess.run(["git", "-C", str(dest), "for-each-ref", "--format=%(objectname) %(refname)",
                          "refs/heads", "refs/tags"], capture_output=True, text=True, check=True).stdout
    return {ref: sha for sha, ref in (line.split(" ", 1) for line in out.splitlines() if line)}


def _remote_refs(url: str) -> dict:
    """{ref: sha} of the branches and tags of a repo on its server (git ls-remote: the network)"""
    out = subprocess.run(["git", "ls-remote", "--heads", "--tags", url], capture_output=True, text=True,
                         check=True, timeout=60).stdout
    return {ref: sha for sha, ref in (line.split("\t", 1) for line in out.splitlines() if line)
            if not ref.endswith("^{}")}


def catalog_status(upstream: bool = False) -> dict:
    """The state of the catalog, without building: each source "built", "never built", "entry or
    engine changed" (its build is of another version of its entry or of the engine: build it), with
    upstream "new commits upstream" (its repo has other branches or tags than its clone: build it)
    or "upstream not reached"; and why the catalog is to assemble again (None: it is the one of
    the builds). Nothing is fetched, built or written"""
    sources, current = [], {}
    for src in SOURCES:
        result_file = BUILD_DIR / f"{src['name']}.json"
        if not result_file.exists():
            state = "never built"
        else:
            head = _stored_head(result_file)
            current[src["name"]] = [head.get("key"), head.get("refs")]
            state = "built" if head.get("key") == source_key(src) else "entry or engine changed"
        build = current.get(src["name"])
        sources.append({"name": src["name"], "repo": src.get("repo", src["name"]), "url": src.get("url"),
                        "state": state, "build": _hash(build)[:16] if build else None})
    if upstream:
        repos = {s["repo"]: s["url"] for s in sources if s["state"] == "built" and s["url"]}

        def compare(repo):
            try:
                local = _clone_refs(repo)
                return repo, (None if local is None else local != _remote_refs(repos[repo]))
            except (subprocess.SubprocessError, OSError):
                return repo, "error"

        with ThreadPoolExecutor(8) as pool:
            changed = dict(pool.map(compare, repos))
        for s in sources:
            if s["repo"] in changed:
                s["state"] = {True: "new commits upstream", "error": "upstream not reached",
                              None: "no clone"}.get(changed[s["repo"]], s["state"])
    for s in sources:
        s.pop("url")
    assemble = None
    try:
        with open(ASSEMBLED_FILE) as f:
            stamp = json.load(f)
    except (OSError, ValueError):
        stamp = None
    if stamp is None:
        assemble = "not recorded (assemble once)"
    elif stamp.get("hardcoded") != _hash(HARDCODED_PUZZLES):
        assemble = "the hardcoded puzzles changed"
    else:
        newer = [n for n, kr in current.items() if stamp["sources"].get(n) != kr]
        if newer:
            assemble = f"new builds: {', '.join(newer)}"
    return {"sources": sources, "assemble": assemble, "upstream": upstream, "checked_at": time.time()}


def stored_results(sources: list) -> dict:
    """{name: result} of the sources from build/<source>.json, without fetching or compiling;
    exits when one is missing or was built by another version of its source or of the engine"""
    results, missing = {}, []
    for src in sources:
        result_file = BUILD_DIR / f"{src['name']}.json"
        key = _hash([src, HISTORY_VERSION, compiler_versions(src.get("language", "chialisp"))])
        stored = None
        if result_file.exists():
            with open(result_file) as f:
                stored = json.load(f)
        if stored is None or stored.get("key") != key:
            missing.append(src["name"])
        else:
            results[src["name"]] = stored
    if missing:
        raise SystemExit(f"no builds of the current version of {', '.join(missing)}: "
                         f"run python PUZZLECATALOGiller.py build --source {' '.join(missing)}")
    return results


ASSEMBLED_FILE = BUILD_DIR / "assembled.json"  # the builds the catalog was assembled from (status)


def source_key(src: dict) -> str:
    """What a build of the source depends on, beside its repo: its entry, the engine, the compiler"""
    return _hash([src, HISTORY_VERSION, compiler_versions(src.get("language", "chialisp"))])


def assembled_stamp(results: dict) -> dict:
    """What the catalog is assembled from: the key and the refs of each source's builds, and the
    hardcoded puzzles"""
    return {"sources": {name: [r.get("key"), r.get("refs")] for name, r in sorted(results.items())},
            "hardcoded": _hash(HARDCODED_PUZZLES)}


def write_assembled(results: dict):
    """The catalog from the builds of every source (results, by name): assembled, reported, written,
    and what it was assembled from (ASSEMBLED_FILE)"""
    start = time.time()
    old_catalog = read_catalog()
    print("\n=== hardcoded ===")
    hardcoded = build_hardcoded_puzzles()
    ordered = [results[src["name"]] for src in SOURCES]
    catalog, report = assemble_catalog(ordered, hardcoded, old_catalog)
    print_report(ordered, catalog, report)
    written = write_catalog(catalog)
    with open(ASSEMBLED_FILE, "w") as f:
        json.dump(assembled_stamp(results), f, indent=1)
    print(f"\ncatalog: {len(old_catalog)} -> {len(catalog)} puzzles"
          + (f", files written: {', '.join(written)}" if written else ", no file changed")
          + f" ({time.time() - start:.0f} s)")


# Main
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Build the puzzle catalog (catalog/puzzles/) from the sources "
                                     "of puzzle_sources.json. Without a step: build, then assemble.")
    parser.add_argument("step", nargs="?", choices=("build", "assemble", "status"),
                        help="build: fetch and build the sources into build/ (no catalog); "
                             "assemble: the catalog from build/, nothing fetched or compiled; "
                             "status: what is to build or assemble, as json (nothing written)")
    parser.add_argument("--upstream", action="store_true",
                        help="with status: also ask each repo's server for new commits (the network)")
    parser.add_argument("--source", nargs="+", metavar="NAME",
                        help="build only these sources (with build, or without a step)")
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1,
                        help="compiles and repos at the same time (default: the number of CPUs; 1: one after the other)")
    args = parser.parse_args()
    if args.step == "status":
        print(json.dumps(catalog_status(args.upstream)))
        sys.exit(0)
    names = {src["name"] for src in SOURCES}
    if args.source and args.step == "assemble":
        parser.error("--source is for build: assemble always uses every source")
    unknown = [n for n in args.source or [] if n not in names]
    if unknown:
        parser.error(f"unknown source: {', '.join(unknown)}")
    chosen = [src for src in SOURCES if not args.source or src["name"] in args.source]
    run_start = time.time()
    if args.step != "assemble":
        built = build_sources(chosen, args.jobs)
        print(f"\nbuilt {len(built)} sources in {time.time() - run_start:.0f} s")
    if args.step != "build":
        built = built if args.step is None else {}
        results = stored_results([src for src in SOURCES if src["name"] not in built])
        results.update(built)
        write_assembled(results)
    print(f"\ndone in {time.time() - run_start:.0f} s")
