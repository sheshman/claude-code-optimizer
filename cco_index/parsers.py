"""Structural Python extraction and explicitly heuristic declaration candidates."""
import ast
import re

DECL = {
    "php":r"^\s*(?:(?:final|abstract|readonly|public|protected|private|static)\s+)*(class|interface|trait|function|const)\s+&?([A-Za-z_]\w*)",
    "javascript":r"^\s*(?:(?:export|default|async)\s+)*(class|function|const|let|var)\s+([A-Za-z_$][\w$]*)",
    "typescript":r"^\s*(?:(?:export|default|async|abstract|declare)\s+)*(class|interface|type|enum|function|const|let|var)\s+([A-Za-z_$][\w$]*)",
    "bash":r"^\s*(?:(function)\s+)?([A-Za-z_]\w*)\s*\(\s*\)\s*\{",
    "powershell":r"^\s*(function|class|enum)\s+([A-Za-z_][\w-]*)",
    "sql":r"^\s*CREATE\s+(?:(?:OR REPLACE)\s+)?(TABLE|VIEW|FUNCTION|PROCEDURE|INDEX)\s+([A-Za-z_][\w.]*)",
}
PATTERNS = {key:re.compile(value,re.I if key in ("powershell","sql") else 0)
            for key,value in DECL.items()}
ROUTE = re.compile(r"^\s*Route::(get|post|put|patch|delete)\s*\(\s*['\"](/[\w/{}/.-]*)['\"]")
NAMESPACE = re.compile(r"^\s*namespace\s+([A-Za-z_][\w\\]*)(?:\s*[;{])")
VALID = re.compile(r"[\w.$:-]{1,180}\Z")


def safe_name(text):
    return text if text and VALID.fullmatch(text) and not text.startswith(("ghp_","github_pat_","sk-ant-")) else None


def qualified(node):
    if isinstance(node,ast.Name):
        return node.id
    if isinstance(node,ast.Attribute):
        parent = qualified(node.value)
        return parent+"."+node.attr if parent else None
    if isinstance(node,ast.Subscript):
        return qualified(node.value)
    return None


def python(raw):
    tree = ast.parse(raw)
    symbols,refs,imports,relations = [],[],[],[]

    def walk(node,parents=()):
        parent = ".".join(item[0] for item in parents)
        next_parents = parents
        if isinstance(node,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)):
            kind = "class" if isinstance(node,ast.ClassDef) else "method" if parents and parents[-1][1]=="class" else "function"
            name = safe_name(node.name)
            if name:
                full = ".".join(filter(None,(parent,name)))
                start = min([node.lineno,*[d.lineno for d in node.decorator_list]])
                if kind=="class":
                    bases = [value for item in node.bases if (value:=safe_name(qualified(item)))]
                    signature = f"class {name}"+("("+", ".join(bases)+")" if bases else "")
                    relations.extend((full,value,"inheritance",node.lineno) for value in bases)
                else:
                    args = node.args
                    params = [safe_name(item.arg) or "_" for item in args.posonlyargs]
                    if params:
                        params.append("/")
                    params.extend(safe_name(item.arg) or "_" for item in args.args)
                    if args.vararg:
                        params.append("*"+(safe_name(args.vararg.arg) or "_"))
                    elif args.kwonlyargs:
                        params.append("*")
                    params.extend(safe_name(item.arg) or "_" for item in args.kwonlyargs)
                    if args.kwarg:
                        params.append("**"+(safe_name(args.kwarg.arg) or "_"))
                    signature = ("async def " if isinstance(node,ast.AsyncFunctionDef) else "def ")+name+"("+", ".join(params)+")"
                    annotation = safe_name(qualified(node.returns))
                    if annotation:
                        signature += " -> "+annotation
                symbols.append((name,full,kind,parent,start,node.end_lineno or node.lineno,signature,"ast"))
                next_parents = (*parents,(name,kind))
        if isinstance(node,ast.Name):
            name = safe_name(node.id)
            if name:
                if isinstance(node.ctx,ast.Load):
                    refs.append((name,name,"name",node.lineno,node.col_offset,parent))
                elif isinstance(node.ctx,ast.Store) and (not parents or parents[-1][1]=="class"):
                    symbols.append((name,".".join(filter(None,(parent,name))),"constant" if name.isupper() else "variable",parent,node.lineno,node.lineno,name,"ast"))
        elif isinstance(node,(ast.Call,ast.Attribute)):
            expression = node.func if isinstance(node,ast.Call) else node
            value = qualified(expression)
            if not value and isinstance(expression,ast.Attribute):
                value = expression.attr
            if value and safe_name(value):
                refs.append((value.rsplit(".",1)[-1],value,"call" if isinstance(node,ast.Call) else "attribute",
                             node.lineno,node.col_offset,parent))
        elif isinstance(node,(ast.Import,ast.ImportFrom)):
            module = None if isinstance(node,ast.Import) else "."*node.level+(node.module or "")
            for alias in node.names:
                target = alias.name if module is None else module
                if safe_name(target):
                    imports.append((target,safe_name(alias.name),safe_name(alias.asname),node.lineno))
        for child in ast.iter_child_nodes(node):
            walk(child,next_parents)

    walk(tree)
    return symbols,refs,imports,relations


def extract(raw,language):
    if language=="python":
        try:
            return (*python(raw),"ast")
        except (SyntaxError,ValueError,RecursionError,UnicodeError):
            return [],[],[],[],"parse-error"
    pattern = PATTERNS.get(language)
    if pattern is None:
        return [],[],[],[],"text"
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        return [],[],[],[],"unsupported-encoding"
    symbols = []
    namespace = ""
    for line,content in enumerate(text.splitlines(),1):
        declaration = NAMESPACE.match(content) if language=="php" else None
        if declaration:
            namespace = safe_name(declaration[1].replace("\\",".")) or ""
            if namespace:
                symbols.append((namespace.split(".")[-1],namespace,"namespace","",line,None,
                                "namespace "+namespace,"candidate"))
            continue
        match = pattern.match(content)
        route = ROUTE.match(content) if language=="php" else None
        if match:
            kind = (match[1] or "function").lower()
            name = safe_name(match[2])
            if name:
                kind = {"const":"constant","let":"variable","var":"variable"}.get(kind,kind)
                symbols.append((name,".".join(filter(None,(namespace,name))),kind,namespace,line,None,kind+" "+name,"candidate"))
        elif route:
            label = (route[1].upper()+" "+route[2])[:180]
            symbols.append((label,label,"route","",line,None,label,"candidate"))
    return symbols,[],[],[],"candidate"
