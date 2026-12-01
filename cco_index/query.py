"""Index navigation with content validation before presenting locations."""
import hashlib
import io
import re
import tokenize

from . import sources, store


def verify(root,row):
    try:
        data,_ = sources.read(root,row["path"])
        if hashlib.sha256(data).hexdigest()==row["digest"]:
            return data
    except (ValueError,OSError):
        pass
    return None


def scope(path=None,lang=None):
    clauses, values = [],[]
    if path:
        prefix = path.rstrip("/")
        sources.parts(prefix)
        clauses.append("(f.path=? OR substr(f.path,1,?)=?)")
        values.extend((prefix,len(prefix)+1,prefix+"/"))
    if lang:
        clauses.append("f.language=?")
        values.append(lang)
    return clauses,values


def current(db,root):
    indexed = store.checkpoint(db,"head")
    if indexed is None:
        raise ValueError("This project has no populated index. Run cco index build.")
    if indexed!=store.head(root):
        raise ValueError("Git revision differs from the index. Run cco index update.")


def candidates(db,root,table,text=None,exact=False,kind=None,path=None,lang=None,limit=30):
    current(db,root)
    clauses,values = scope(path,lang)
    order = "f.path"
    if table=="symbols":
        order="f.path,d.start"
        if text:
            if exact:
                clauses.append("(d.name=? OR d.qualified=?)")
                values.extend((text,text))
            else:
                clauses.append("(instr(casefold(d.name),casefold(?))>0 OR instr(casefold(d.qualified),casefold(?))>0)")
                values.extend((text,text))
        if kind:
            clauses.append("d.kind=?")
            values.append(kind)
    elif table=="refs":
        order="f.path,d.line,d.column"
        clauses.append("(d.name=? OR d.expression=?)")
        values.extend((text,text))
        if kind:
            clauses.append("d.kind=?")
            values.append(kind)
    elif table=="relations":
        order="f.path,d.line"
        if text:
            clauses.append("(d.target=? OR d.child=?)")
            values.extend((text,text))
    else:
        order="f.path,d.line"
    where = " WHERE "+" AND ".join(clauses) if clauses else ""
    sql = ("SELECT d.*,f.path,f.language,f.digest FROM "+table+" d JOIN files f ON d.file=f.id"+
           where+" ORDER BY "+order+" LIMIT ?")
    confirmed,stale = [],set()
    checked = {}
    considered = 0
    budget = limit+1
    for item in db.execute(sql,(*values,budget)):
        considered += 1
        relative = item["path"]
        if relative not in checked:
            checked[relative] = verify(root,item) is not None
        if not checked[relative]:
            stale.add(relative)
            continue
        confirmed.append({key:item[key] for key in item.keys() if key not in ("digest","file")})
    return {
        "matches":confirmed[:limit],"stale":sorted(stale),"truncated":considered>limit,
        "coverage":"Indexed results validate candidate file hashes. Run index update to discover new or moved symbols.",
    }


def text_references(db,root,text,path=None,lang=None,limit=30):
    if not text or len(text)>180 or any(c in text for c in ("\r","\n","\0")):
        raise ValueError("Use a single-line reference search term")
    current(db,root)
    clauses,values = scope(path,lang)
    where = " WHERE "+" AND ".join(clauses) if clauses else ""
    pattern = re.compile(r"(?<![\w$])"+re.escape(text)+r"(?![\w$])")
    results,stale = [],[]
    for row in db.execute("SELECT f.* FROM files f"+where+" ORDER BY f.path",values):
        raw = verify(root,row)
        if raw is None:
            if len(stale)<limit:
                stale.append(row["path"])
            continue
        try:
            lines = source_lines(raw,row["language"])
        except (SyntaxError,UnicodeError):
            continue
        for number,line in enumerate(lines,1):
            match = pattern.search(line)
            if match:
                results.append({"path":row["path"],"language":row["language"],"line":number,
                                "column":match.start()+1,"quality":"text-candidate"})
                if len(results)>limit:
                    return {"matches":results[:limit],"stale":stale,"truncated":True}
    return {"matches":results,"stale":stale,"truncated":False}


def source_lines(raw,language):
    encoding = tokenize.detect_encoding(io.BytesIO(raw).readline)[0] if language=="python" else "utf-8-sig"
    return io.StringIO(raw.decode(encoding).replace("\r\n","\n").replace("\r","\n")).readlines()


def read_source(root,path,start=None,end=None,full=False,data=None):
    if data is None:
        data,_ = sources.read(root,path)
    lines = source_lines(data,sources.language(path))
    if full:
        if start is not None or end is not None:
            raise ValueError("Choose --full or an explicit range")
        start,end = 1,len(lines)
    else:
        if start is not None and end is not None and (start<1 or end<start or end>len(lines)):
            raise ValueError("Requested line range is outside the current file")
        if start is None or end is None:
            raise ValueError("Choose both --start and --end, or use --full")
    selected = "".join(lines[start-1:end])
    return {"path":path,"start":start,"end":end,"text":selected,"returned_bytes":len(selected.encode()),
            "returned_lines":max(0,end-start+1),"full_file_bytes":len(data),"full_file_lines":len(lines)}
