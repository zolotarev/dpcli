"""Cognitive complexity of functions (close to Sonar's), parsed by ast-grep: the task's new or grown functions over a limit."""
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

_JS = {"fn": "function_declaration generator_function_declaration method_definition",
       "anon": "arrow_function function_expression generator_function",
       "nest": "if_statement for_statement for_in_statement while_statement do_statement switch_statement catch_clause ternary_expression",
       "logic": "binary_expression"}
# node kinds: fn/anon — functions; nest — +1 and +1 per level around it; elif — +1; logic — +1 per run of one operator
LANGS = {
    "JavaScript": _JS, "TypeScript": _JS, "Tsx": _JS,
    "Python": {"fn": "function_definition", "anon": "lambda", "elif": "elif_clause", "logic": "boolean_operator",
               "nest": "if_statement for_statement while_statement except_clause match_statement conditional_expression"},
    "Go": {"fn": "function_declaration method_declaration", "anon": "func_literal", "logic": "binary_expression",
           "nest": "if_statement for_statement expression_switch_statement type_switch_statement select_statement"},
    "Rust": {"fn": "function_item", "anon": "closure_expression", "logic": "binary_expression",
             "nest": "if_expression for_expression while_expression loop_expression match_expression"},
    "Java": {"fn": "method_declaration constructor_declaration", "anon": "lambda_expression", "logic": "binary_expression",
             "nest": "if_statement for_statement enhanced_for_statement while_statement do_statement switch_expression "
                     "catch_clause ternary_expression"},
}
EXT = {".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript", ".ts": "TypeScript", ".mts": "TypeScript",
       ".cts": "TypeScript", ".tsx": "Tsx", ".py": "Python", ".go": "Go", ".rs": "Rust", ".java": "Java"}
UNSUPPORTED = {".c", ".cc", ".cpp", ".cs", ".h", ".hpp", ".kt", ".php", ".rb", ".scala", ".svelte", ".swift", ".vue"}
GENERATED = re.compile(rb"@generated|do not edit", re.I)
NAMED = re.compile(r"\b(?:function\s*\*?|def|func|fn)\s+(?:\([^)]*\)\s*)?([\w$]+)")
METHOD = re.compile(r"([\w$#]+)\s*(?:<[^(]*>)?\(")
REASON = re.compile(r"\bcomplexity:[^\w\n]*(\w.*)")


def rules(lang):
    ops = ("and", "or") if lang == "Python" else ("&&", "||")
    out = []
    for cat, kinds in LANGS[lang].items():
        kinds = "any: [" + ", ".join(f"{{kind: {k}}}" for k in kinds.split()) + "]"
        for rid, extra in [(op, f", has: {{field: operator, regex: '^{re.escape(op)}$'}}") for op in ops] if cat == "logic" else [(cat, "")]:
            out.append(f"id: '{rid}'\nlanguage: {lang}\nrule: {{{kinds}{extra}}}")
    return "\n---\n".join(out)


def parse(lang, src):
    """[(start, end, category)] in bytes, outer nodes first; None — ast-grep could not read the file."""
    r = subprocess.run(["ast-grep", "scan", "--inline-rules", rules(lang), "--stdin", "--json=compact"], input=src,
                       capture_output=True, cwd=tempfile.gettempdir())  # cwd: not the project's sgconfig.yml
    try:
        found = json.loads(r.stdout)
    except ValueError:
        return None
    at = [(m["range"]["byteOffset"]["start"], m["range"]["byteOffset"]["end"], m["ruleId"]) for m in found]
    return sorted(at, key=lambda n: (n[0], -n[1]))


def functions(src, nodes):
    """[{name, line, score, reason}]; a nested function is scored on its own, code outside functions is not.
    shortcut: a plain `else` (+1 in Sonar) is not counted, not every grammar has a node for it."""
    out, stack = [], []  # stack: enclosing (end, category, function)
    for start, end, cat in nodes:
        while stack and stack[-1][0] <= start:
            stack.pop()
        fn = stack[-1][2] if stack else None
        if cat in ("fn", "anon"):
            fn = {"name": name_of(src, start, end, cat), "line": src.count(b"\n", 0, start) + 1, "score": 0, "reason": reason(src, start)}
            out.append(fn)
        elif fn:
            if cat == "nest" and re.search(rb"\belse\s*$", src[max(0, start - 40):start]):
                cat = "elif"
            around = [c for _, c, f in stack if f is fn]
            if cat == "nest":
                fn["score"] += 1 + around.count("nest")
            elif cat == "elif" or cat != around[-1]:  # a && b && c is one run
                fn["score"] += 1
        stack.append((end, cat, fn))
    return out


def name_of(src, start, end, cat):
    text = src[start:min(end, start + 2000)].decode(errors="replace")
    if cat == "fn":
        m = NAMED.search(text) or METHOD.search(re.sub(r"@[\w.]+(\([^)]*\))?\s*", "", text))
    else:  # const name = …, name: …, else the call it is passed to
        before = src[src.rfind(b"\n", 0, start) + 1:start].decode(errors="replace")
        m = re.search(r"([\w$]+)\s*[:=][^=;]*$", before) or re.search(r"([\w$]+)\([^()]*$", before)
    return m[1] if m else "anonymous"


def reason(src, start):
    """Text of a `complexity: <why>` comment right above the function (among its comments and decorators)."""
    for ln in reversed(src[:src.rfind(b"\n", 0, start) + 1].decode(errors="replace").splitlines()):
        if not re.match(r"\s*(#|//|/?\*|@)", ln):
            return None
        if m := REASON.search(ln):
            return m[1].replace("*/", "").strip()
    return None


def scan(files, read):
    """({file: its functions}, [files ast-grep could not read]); generated files are left out."""
    out, bad = {}, []
    for f in files:
        src = read(f) if Path(f).suffix in EXT else None
        if not src or GENERATED.search(src[:500]):
            continue
        nodes = parse(EXT[Path(f).suffix], src)
        if nodes is None:
            bad.append(f)
        else:
            out[f] = functions(src, nodes)
    return out, bad


def grown(big, old):
    """Those of big [(file, function)] that no old function of the same name matches: each old one vouches for one."""
    was, out = {}, []
    for x in sorted((x for fns in old.values() for x in fns), key=lambda x: x["score"]):
        was.setdefault(x["name"], []).append(x["score"])
    for f, x in sorted(big, key=lambda p: -p[1]["score"]):
        scores = was.get(x["name"])
        if scores and scores[-1] >= x["score"]:
            scores.pop()
        else:
            out.append((f, x))
    return out


def check(files, read_new, read_old, old_files, limit):
    """(True | "warn" | False | None = skipped, text) for the task's files; None — no code among them.
    A function counts when it is over the limit and no function of that name was as complex in old_files (moves are fine)."""
    other = ", ".join(sorted({Path(f).suffix for f in files} & UNSUPPORTED))
    if not any(Path(f).suffix in EXT for f in files):
        return (None, f"skipped: no support for {other}") if other else None
    if not shutil.which("ast-grep"):
        return None, "skipped: ast-grep not installed (install.sh --tools)"
    new, bad = scan(files, read_new)
    note = "".join(f"; {k}: {v}" for k, v in (("not checked", other), ("not parsed", ", ".join(bad))) if v)
    big = [(f, x) for f, fns in new.items() for x in fns if x["score"] > limit]
    over = grown(big, scan(old_files, read_old)[0]) if big else []
    if not over:
        return True, f"{sum(map(len, new.values()))} function(s), none new or grown over {limit}{note}"
    fail = [p for p in over if not p[1]["reason"]]
    lines = [f"{f}:{x['line']} {x['name']} {x['score']} > {limit}" + (f" — {x['reason']}" if x["reason"] else "") for f, x in fail or over]
    if fail:
        lines.append("simplify (early returns, split by meaning), then accept again; truly needed — a comment above: complexity: <why>")
    return (False if fail else "warn"), "\n    ".join(lines) + note
