"""Dev helper: extract (name, type, default) props from a React Bits TS component source.
Used by build_reactbits_manifest.py; not needed at run time."""
import re


def _find_block(src: str, start: int) -> str:
    """Text of the {...} block whose opening brace is at `start`."""
    depth = 0
    for i in range(start, len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return src[start + 1:i]
    return ""


def props_type_body(src: str, name: str) -> str:
    m = re.search(r"export\s+(?:interface|type)\s+%sProps\b[^{=]*(?:=\s*[^{]*)?\{" % re.escape(name), src)
    if not m:
        m = re.search(r"(?:interface|type)\s+\w*Props\b[^{=]*(?:=\s*[^{]*)?\{", src)
    if not m:
        return ""
    return _find_block(src, m.end() - 1)


def split_top_level(body: str):
    """Split a type body on ; or newline at depth 0."""
    out, cur, depth = [], "", 0
    for ch in body:
        if ch in "{([<":
            depth += 1
        elif ch in "})]>":
            depth -= 1
        if ch in ";\n" and depth <= 0:
            if cur.strip():
                out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def defaults_from_signature(src: str, name: str) -> dict:
    m = re.search(r"(?:const|function)\s+%s\b[^=({]*(?:=\s*)?(?:\(\s*|\(\{)?\{?" % re.escape(name), src)
    # find the destructuring pattern `({ a = 1, b = 'x' ... }: Props)`
    m = re.search(r"%s\s*[:=(][^{]*\(\s*\{" % re.escape(name), src) or \
        re.search(r"function\s+%s\s*\(\s*\{" % re.escape(name), src) or \
        re.search(r"const\s+%s\s*[^=]*=\s*(?:React\.)?(?:forwardRef|memo)?\s*\(?\s*\(\s*\{" % re.escape(name), src)
    if not m:
        return {}
    body = _find_block(src, m.end() - 1)
    defaults = {}
    for part in split_top_level(body.replace(",", ";") if False else _commas_to_semis(body)):
        mm = re.match(r"(\w+)\s*(?::\s*\w+\s*)?=\s*(.+)$", part, re.S)
        if mm:
            defaults[mm.group(1)] = " ".join(mm.group(2).split())[:60]
    return defaults


def _commas_to_semis(body: str) -> str:
    out, depth = "", 0
    for ch in body:
        if ch in "{([<":
            depth += 1
        elif ch in "})]>":
            depth -= 1
        out += ";" if (ch == "," and depth <= 0) else ch
    return out


def extract_props(src: str, name: str, limit: int = 14):
    body = props_type_body(src, name)
    defaults = defaults_from_signature(src, name)
    props = []
    for part in split_top_level(body):
        m = re.match(r"(?:readonly\s+)?(\w+)(\?)?\s*:\s*(.+)$", part, re.S)
        if not m:
            continue
        pname, _, ptype = m.groups()
        ptype = " ".join(ptype.split())
        if len(ptype) > 70:
            ptype = ptype[:67] + "..."
        props.append({"name": pname, "type": ptype, "default": defaults.get(pname)})
        if len(props) >= limit:
            break
    return props
