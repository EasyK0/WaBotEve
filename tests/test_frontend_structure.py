"""Structure checks for the panel page's own code (panel_static, not the Ops build).

A second top-level function with the same name silently replaces the first in a classic
script (the second spark() did, 1.21.0), and an #id the script asks for but the page never
has fails only when that code runs.
"""

import re
from collections import Counter
from itertools import accumulate
from pathlib import Path

from page_source import imports, script_names, style_names, tab_modules

STATIC = Path(__file__).resolve().parents[1] / "src" / "wabot" / "panel_static"
TOP_LEVEL = re.compile(
    r"^(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)|^(?:export\s+)?(?:let|const|var|class)\s+([A-Za-z_$][\w$]*)",
    re.M,
)


def page_scripts() -> list[Path]:
    """Every script of the page itself: no service worker, no Ops dashboard build."""
    return sorted(
        path
        for path in STATIC.rglob("*.js")
        if path.name != "sw.js" and "ops" not in path.relative_to(STATIC).parts
    )


def top_level_names(text: str) -> list[str]:
    return [a or b for a, b in TOP_LEVEL.findall(text)]


def test_no_top_level_name_is_defined_twice():
    names = Counter()
    for path in page_scripts():
        names.update(top_level_names(path.read_text(encoding="utf-8")))
    assert [name for name, count in names.items() if count > 1] == []


def test_every_id_the_script_asks_for_exists():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    scripts = "\n".join(path.read_text(encoding="utf-8") for path in page_scripts())
    wanted = set(re.findall(r"""\$\(\s*'#([\w-]+)'\s*\)""", scripts))
    wanted |= set(re.findall(r"""getElementById\(\s*'([\w-]+)'\s*\)""", scripts))
    known = set(re.findall(r'\bid="([\w-]+)"', html))
    known |= set(re.findall(r"""\bid:\s*'([\w-]+)'""", scripts))  # made by el(...)
    known |= set(re.findall(r"""\.id\s*=\s*'([\w-]+)'""", scripts))
    assert sorted(wanted - known) == []


def test_every_script_is_a_module_the_page_runs():
    # index.html loads main.js only (ADR 0004): a file no module imports would never run.
    names = script_names()
    assert sorted(names) == sorted(path.relative_to(STATIC).as_posix() for path in page_scripts())
    assert len(names) == len(set(names))
    # The tabs' own modules come after main.js, each on its own (core/tabs.js): no module
    # imports one, so one that fails to load leaves its tab out and not the whole page.
    tabs = list(tab_modules().values())
    assert names[names.index("main.js") + 1 :] == tabs
    for name in names:
        assert not set(imports(name)) & set(tabs), name


def test_every_style_file_is_linked_and_in_a_cascade_layer():
    # ADR 0006: the layer order is declared once, in the first file the page loads. A rule
    # outside any layer would win over all of them; !important is kept for hiding only.
    names = style_names()
    files = [p.relative_to(STATIC).as_posix() for p in STATIC.rglob("*.css")]
    assert sorted(names) == sorted(f for f in files if not f.startswith("ops/"))
    assert names[0] == "core/tokens.css"
    order = "@layer base, layout, components, tabs;"
    important = []
    for name in names:
        text = (STATIC / name).read_text(encoding="utf-8")
        important += [line.strip() for line in text.splitlines() if "!important" in line]
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S).strip()
        if name == names[0]:
            text = text.removeprefix(order).strip()
        assert order not in text, name
        # The whole file is one layer block: its brace closes at the end of the file.
        assert re.match(r"@layer (base|layout|components|tabs) \{", text), name
        depth = list(accumulate(1 if c == "{" else -1 for c in text if c in "{}"))
        assert depth[-1] == 0 and 0 not in depth[:-1], name
    assert sorted(important) == [*["display: none !important;"] * 3, "height: auto !important;"]


# What a top-level statement of a module may be: imports, exports and declarations.
DECLARATION = re.compile(r"^(?:import|export|(?:async\s+)?function|const|let|class)\b")
# A declaration that reads the page, the browser or its storage while the module loads.
LOAD_TIME_WORK = re.compile(
    r"\b(?:document|window|navigator|localStorage|sessionStorage)\.|\bfetch\(|\$\$?\("
)
DEFINES_A_FUNCTION = re.compile(r"=\s*(?:async\s*)?(?:\([^)]*\)|[\w$]+)\s*=>")
# const x = (() => ...)(): a function run at once.
RUN_AT_ONCE = re.compile(r"=\s*\((?:async\s*)?(?:\([^)]*\)\s*=>|function\b)")


def test_no_module_does_work_when_it_loads():
    # Start-up is main.js's (ADR 0007): the other modules only declare, so the order of the
    # imports never matters and a module can be read without running the page.
    for name in script_names():
        if name == "main.js":
            continue
        for line in (STATIC / name).read_text(encoding="utf-8").splitlines():
            if not line or line[0] in " \t})]" or line.startswith("//"):
                continue  # inside a statement, or a comment
            assert DECLARATION.match(line), f"{name}: {line}"
            if re.match(r"(?:export\s+)?(?:const|let)\b", line):
                assert not RUN_AT_ONCE.search(line), f"{name}: {line}"
                if not DEFINES_A_FUNCTION.search(line):
                    assert not LOAD_TIME_WORK.search(line), f"{name}: {line}"


def _exports(name: str) -> set[str]:
    found = re.search(r"^export \{([^}]*)\};", (STATIC / name).read_text(encoding="utf-8"), re.M)
    return {n.strip() for n in found[1].split(",")} if found else set()


def test_main_starts_every_module_once_in_order():
    main = (STATIC / "main.js").read_text(encoding="utf-8")
    # Each step through start(), so one that fails does not stop the others; a tab's own
    # module (tabs.<name>) is loaded before the first step.
    steps = re.findall(r"^start\((?:\(\) => )?([\w$.]+?)(?:\(\))?\);$", main, re.M)
    assert len(steps) == main.count("\nstart(")
    assert not re.search(r"^[\w$.]+\(\);$", main, re.M)
    assert main.index("await loadTabs();") < main.index("\nstart(")
    assert "try { step(); } catch (e) { console.error(" in main
    started = [step.split(".")[-1] if step.startswith("tabs.") else step for step in steps]
    inits = []  # every init the modules have: initX() functions and the classes' init()
    for path in page_scripts():
        text = path.read_text(encoding="utf-8")
        inits += re.findall(r"^function (init[A-Z]\w*)\(\)", text, re.M)
        for instance, cls in re.findall(r"^const (\w+) = new (\w+)\(\);$", text, re.M):
            body = text[text.index(f"class {cls} {{") :]
            if re.search(r"^  init\(\) \{", body[: body.index("\n}\n")], re.M):
                inits.append(instance + ".init")
    assert sorted(started) == sorted(inits) and len(started) == len(set(started))
    # Each one comes from the module that exports it.
    imported = {
        n.strip(): module
        for names, module in re.findall(r"^import \{([^}]*)\} from '/([^']+)';", main, re.M)
        for n in names.split(",")
    }
    imported |= {"tabs." + name: module for name, module in tab_modules().items()}
    for step in steps:  # initX and chat.init by their own name, tabs.<name>.initX by initX
        root, name = step.rsplit(".", 1) if step.startswith("tabs.") else [step.split(".")[0]] * 2
        assert root in imported and name in _exports(imported[root]), step
    # The look and the language before anything is drawn; the map before its windows.
    assert started[0] == "initI18n"
    assert started.index("map.init") < started.index("initUi") < started.index("initMapWindows")
    assert main.rstrip().endswith("api('/api/me').then(showApp).catch(() => showLogin());")
