// Compiles the preview's Python ahead of time, with the same Python that runs it, so that a phone does not have to.
// node preview_compile.mjs <engine folder> <zip file of the library that will be sent> <file of {"library": {path: source}, "app": {path: source}}> <file to write>
// Writes {"library": {path: base64}, "app": {path: base64}} with each .py replaced by its .pyc, and the pages' templates.

import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [engine, library, sources, out] = process.argv.slice(2).map((each) => resolve(each));
const { loadPyodide } = await import(pathToFileURL(`${engine}/pyodide.mjs`));
const python = await loadPyodide({ indexURL: `${engine}/`, stdLibURL: library });
python.globals.set("sources", readFileSync(sources, "utf-8"));
writeFileSync(out, python.runPython(`
import base64, json, sys
from importlib._bootstrap_external import _code_to_timestamp_pyc
from pathlib import Path

given = json.loads(sources)
for path, source in given["app"].items():
    place = Path("/app", path)
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text(source, encoding="utf-8")

def bare(code):
    """Without the line numbers, which with the docstrings are a third of the size. A traceback still names each function."""
    return code.replace(co_linetable=b"", co_consts=tuple(bare(each) if hasattr(each, "co_code") else each for each in code.co_consts))

def compiled(files, root):
    found = {}
    for path, source in files.items():
        if path.endswith(".py"):
            found[path + "c"] = _code_to_timestamp_pyc(bare(compile(source, f"{root}/{path}", "exec", dont_inherit=True, optimize=2)))
        else:
            found[path] = source.encode()
    return found

app = compiled(given["app"], "/app")
sys.path.insert(0, "/app")
from jinja2 import FileSystemBytecodeCache
from nrlstats import create_app
from nrlstats.packing import TEMPLATES

Path("/app", TEMPLATES).mkdir()
site = create_app("/app/none.db")
site.test_client().get("/")  # so that a part of the library that is needed and was not sent stops the build
templates = site.jinja_env
templates.bytecode_cache = FileSystemBytecodeCache(f"/app/{TEMPLATES}")
for name in templates.list_templates():
    templates.get_template(name)
for path in Path("/app", TEMPLATES).iterdir():
    app[f"{TEMPLATES}/{path.name}"] = path.read_bytes()

json.dumps({name: {path: base64.b64encode(held).decode() for path, held in files.items()}
            for name, files in (("library", compiled(given["library"], "/lib")), ("app", app))})
`));
