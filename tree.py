"""Small read-only decoder for trusted flattened device trees."""

from struct import unpack_from, iter_unpack


def nums(b):
    return tuple(n for (n,) in iter_unpack(">I", b))


def string(b):
    return b.rstrip(b"\0").decode("ascii")


def tree(path):
    data = path.read_bytes()
    magic, size, i, strings = unpack_from(">4I", data)
    if magic != 0xD00DFEED or size > len(data):
        raise ValueError(path)
    nodes = {}
    names = []
    while i < size:
        (token,) = unpack_from(">I", data, i)
        i += 4
        if token == 1:
            end = data.index(0, i)
            names.append(string(data[i:end]))
            nodes["/".join(names)] = {}
            i = (end + 4) & ~3
        elif token == 2:
            names.pop()
        elif token == 3:
            length, off = unpack_from(">II", data, i)
            i += 8
            start = strings + off
            key = string(data[start : data.index(0, start)])
            nodes["/".join(names)][key] = data[i : i + length]
            i = (i + length + 3) & ~3
        elif token == 4:
            continue
        elif token == 9 and not names:
            return nodes
        else:
            raise ValueError(f"bad FDT token {token} at {i - 4}")
    raise ValueError("missing FDT_END")


def refs(nodes):
    return {nums(n["phandle"])[0]: p for p, n in nodes.items() if "phandle" in n}
