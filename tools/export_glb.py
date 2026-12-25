#!/usr/bin/env python3
"""export_glb.py — STEP (AP214, экспорт cq.Assembly) -> GLB для веб-вьювера.

Читает сборку через XCAF (STEPCAFControl_Reader): имена деталей с меток
компонентов, цвета — с меток солидов (STYLED_ITEM в STEP сидит на солидах,
поэтому IsSame по локациям не работает — свиваем по IsPartner).
Тесселяция BRepMesh, сварка вершин np.unique, сглаженные нормали.
Z-up -> Y-up и мм -> м вшиты в корневой узел GLB.
"""
import argparse
import json
import struct
import sys
import time
from collections import OrderedDict

import numpy as np

from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TDocStd import TDocStd_Document
from OCP.TCollection import TCollection_ExtendedString
from OCP.XCAFDoc import (
    XCAFDoc_DocumentTool,
    XCAFDoc_ColorTool,
    XCAFDoc_ColorType,
    XCAFDoc_ShapeTool,
)
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_LabelSequence, TDF_Label, TDF_ChildIterator
from OCP.IFSelect import IFSelect_ReturnStatus
from OCP.Quantity import Quantity_Color, Quantity_ColorRGBA
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID, TopAbs_Orientation
from OCP.TopoDS import TopoDS
from OCP.BRep import BRep_Tool
from OCP.TopLoc import TopLoc_Location


def read_step(path):
    """STEP -> [(name, [solid_shape, ...])] + палитра солидов (IsPartner)."""
    doc = TDocStd_Document(TCollection_ExtendedString("doc"))
    r = STEPCAFControl_Reader()
    r.SetNameMode(True)
    r.SetColorMode(True)
    if r.ReadFile(path) != IFSelect_ReturnStatus.IFSelect_RetDone:
        sys.exit("не могу прочитать STEP: " + path)
    r.Transfer(doc)
    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    ct = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())

    # все метки документа: цвета висят на метках солидов
    rgba = Quantity_ColorRGBA()
    rgb = Quantity_Color()
    colored = []  # [(r,g,b,a,shape)]
    it = TDF_ChildIterator(doc.Main(), True)
    while it.More():
        lab = it.Value()
        it.Next()
        for ctype in (XCAFDoc_ColorType.XCAFDoc_ColorSurf, XCAFDoc_ColorType.XCAFDoc_ColorGen):
            if XCAFDoc_ColorTool.GetColor_s(lab, ctype, rgba):
                c = rgba.GetRGB()
                colored.append((c.Red(), c.Green(), c.Blue(), rgba.Alpha(),
                                XCAFDoc_ShapeTool.GetShape_s(lab)))
                break
            if XCAFDoc_ColorTool.GetColor_s(lab, ctype, rgb):
                colored.append((rgb.Red(), rgb.Green(), rgb.Blue(), 1.0,
                                XCAFDoc_ShapeTool.GetShape_s(lab)))
                break

    def name_of(label):
        attr = TDataStd_Name()
        if label.FindAttribute(TDataStd_Name.GetID_s(), attr):
            return attr.Get().ToExtString()
        return None

    free = TDF_LabelSequence()
    st.GetFreeShapes(free)
    parts = []
    for i in range(1, free.Length() + 1):
        root = free.Value(i)
        if not XCAFDoc_ShapeTool.IsAssembly_s(root):
            continue
        comps = TDF_LabelSequence()
        XCAFDoc_ShapeTool.GetComponents_s(root, comps)
        for j in range(1, comps.Length() + 1):
            lab = comps.Value(j)
            shape = XCAFDoc_ShapeTool.GetShape_s(lab)
            solids = []
            ex = TopExp_Explorer(shape, TopAbs_SOLID)
            while ex.More():
                solids.append(ex.Current())
                ex.Next()
            parts.append({"name": name_of(lab) or "part_%d" % j, "solids": solids})

    # цвет солида: по TShape (локации сборки не важны)
    def color_of(solid):
        for c in colored:
            if c[4] is not None and c[4].IsPartner(solid):
                return c
        return (0.72, 0.73, 0.75, 1.0)  # дефолт — сталь

    for p in parts:
        p["solids"] = [(s, color_of(s)) for s in p["solids"]]
    return parts, len(colored)


def tessellate_part(part, lin, ang):
    """Деталь -> {color: (positions f32 (n,3), normals f32 (n,3), indices (m,3) i32)}."""
    shapes = [s for s, _ in part["solids"]]
    if not shapes:
        return {}
    # мешим весь компаунд разом
    from OCP.TopoDS import TopoDS_Compound
    from OCP.BRep import BRep_Builder
    comp = TopoDS_Compound()
    b = BRep_Builder()
    b.MakeCompound(comp)
    for s in shapes:
        b.Add(comp, s)
    BRepMesh_IncrementalMesh(comp, lin, False, ang, True)

    groups = {}  # color -> {"pos": [np], "tri": [np]}
    for solid, col in part["solids"]:
        g = groups.setdefault(col, {"pos": [], "tri": [], "off": 0})
        ex = TopExp_Explorer(solid, TopAbs_FACE)
        while ex.More():
            face = TopoDS.Face_s(ex.Current())
            ex.Next()
            loc = TopLoc_Location()
            tri = BRep_Tool.Triangulation_s(face, loc)
            if tri is None or tri.NbTriangles() == 0:
                continue
            trsf = loc.Transformation()
            n = tri.NbNodes()
            pts = np.empty((n, 3), np.float64)
            for i in range(1, n + 1):
                p = tri.Node(i).Transformed(trsf)
                pts[i - 1] = (p.X(), p.Y(), p.Z())
            m = tri.NbTriangles()
            tris = np.empty((m, 3), np.int64)
            for i in range(1, m + 1):
                a, bb, c = tri.Triangle(i).Get()
                tris[i - 1] = (a - 1, bb - 1, c - 1)
            if face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
                tris = tris[:, [0, 2, 1]]
            g["pos"].append(pts)
            g["tri"].append(tris + g["off"])
            g["off"] += n

    out = OrderedDict()
    for col, g in groups.items():
        pos = np.concatenate(g["pos"]).astype(np.float32)
        tri = np.concatenate(g["tri"]).astype(np.int64)
        # сварка вершин (точное совпадение f32) + сглаженные нормали
        uq, inv = np.unique(pos, axis=0, return_inverse=True)
        idx = inv[tri].astype(np.int64)
        p3 = uq[idx]  # (m,3,3)
        fn = np.cross(p3[:, 1] - p3[:, 0], p3[:, 2] - p3[:, 0])
        ln = np.linalg.norm(fn, axis=1)
        ln[ln == 0] = 1.0
        fn = fn / ln[:, None]
        nrm = np.zeros((len(uq), 3), np.float64)
        for corner in range(3):
            np.add.at(nrm, idx[:, corner], fn)
        ln2 = np.linalg.norm(nrm, axis=1)
        ln2[ln2 == 0] = 1.0
        nrm = (nrm / ln2[:, None]).astype(np.float32)
        out[col] = (uq.astype(np.float32), nrm, idx)
    return out


def hexcol(c):
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(v * 255))) for v in c[:3])


def build_glb(parts, lin, ang):
    binbuf = bytearray()
    views = []
    accessors = []
    meshes = []
    materials = OrderedDict()
    nodes = []

    def chunk(data, target=34962):
        while len(binbuf) % 4:
            binbuf.append(0)
        views.append({"buffer": 0, "byteOffset": len(binbuf), "byteLength": len(data), "target": target})
        binbuf.extend(data)

    def accessor(view_idx, ctype, ncomp, mn=None, mx=None):
        acc = {"bufferView": view_idx, "componentType": ctype, "count": None, "type": {1: "SCALAR", 3: "VEC3"}[ncomp]}
        if mn is not None:
            acc["min"] = [round(float(x), 6) for x in mn]
            acc["max"] = [round(float(x), 6) for x in mx]
        accessors.append(acc)
        return len(accessors) - 1

    T_INT_S = 5121, 5123, 5125  # u8, u16, u32
    tri_total = 0
    for pi, p in enumerate(parts):
        groups = tessellate_part(p, lin, ang)
        prims = []
        for col, (uq, nrm, idx) in groups.items():
            mat_key = hexcol(col)
            alpha = float(col[3]) if len(col) > 3 else 1.0
            if mat_key not in materials:
                materials[mat_key] = {
                    "name": "m_" + mat_key[1:],
                    "pbrMetallicRoughness": {
                        "baseColorFactor": [round(col[0], 5), round(col[1], 5), round(col[2], 5), alpha],
                        "metalnessFactor": 0.2,
                        "roughnessFactor": 0.5,
                    },
                    "doubleSided": alpha < 1.0,
                }
                if alpha < 1.0:
                    materials[mat_key]["alphaMode"] = "BLEND"
            m_idx = list(materials).index(mat_key)

            chunk(uq.tobytes())
            a_pos = accessor(len(views) - 1, 5126, 3, uq.min(0), uq.max(0))
            chunk(nrm.tobytes())
            a_nrm = accessor(len(views) - 1, 5126, 3)
            if len(uq) <= 65535:
                idata = idx.astype("<u2")
                ctype = 5123
            else:
                idata = idx.astype("<u4")
                ctype = 5125
            chunk(idata.tobytes(), target=34963)
            a_idx = accessor(len(views) - 1, ctype, 1)
            accessors[a_idx]["count"] = int(idata.size)
            accessors[a_pos]["count"] = int(len(uq))
            accessors[a_nrm]["count"] = int(len(uq))
            prims.append({"attributes": {"POSITION": a_pos, "NORMAL": a_nrm},
                          "indices": a_idx, "material": m_idx})
            tri_total += int(len(idx))
        if prims:
            meshes.append({"name": p["name"], "primitives": prims})
            nodes.append({"name": p["name"], "mesh": len(meshes) - 1})

    # корень — узел 0; части — узлы 1..N (children с 1, иначе корень зациклит сам себя)
    root = {
        "name": "stend",
        "rotation": [-0.7071067811865476, 0.0, 0.0, 0.7071067811865476],  # Z-up -> Y-up
        "scale": [0.001, 0.001, 0.001],  # мм -> м
        "children": list(range(1, len(nodes) + 1)),
    }

    gltf = {
        "asset": {"version": "2.0", "generator": "tools/export_glb.py (OCCT 7.9)"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [root] + nodes,
        "meshes": meshes,
        "materials": list(materials.values()),
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(binbuf)}],
    }
    check_graph(gltf, len(nodes))
    js = json.dumps(gltf, separators=(",", ":"), ensure_ascii=False).encode()
    while len(js) % 4:
        js += b" "
    binb = bytes(binbuf)
    while len(binb) % 4:
        binb += b"\x00"
    total = 12 + 8 + len(js) + 8 + len(binb)
    return struct.pack("<4sII", b"glTF", 2, total) + \
        struct.pack("<II", len(js), 0x4E4F534A) + js + \
        struct.pack("<II", len(binb), 0x004E4942) + binb, tri_total


def check_graph(gltf, n_parts):
    """Регрессионный тест графа: ацикличность от корня и покрытие всех частей.
    Цикл в графе узлов убивает GLTFLoader переполнением стека — ловим тут."""
    seen, stack = set(), [0]
    while stack:
        i = stack.pop()
        if i in seen:
            raise RuntimeError("цикл в графе узлов GLB (узел %d)" % i)
        seen.add(i)
        stack.extend(gltf["nodes"][i].get("children", []))
    missing = set(range(1, n_parts + 1)) - seen
    if missing:
        raise RuntimeError("узлы-сироты вне сцены: %s" % sorted(missing)[:5])
    if len(seen) != n_parts + 1:
        raise RuntimeError("узлов в сцене %d, ожидалось %d" % (len(seen), n_parts + 1))


def main():
    ap = argparse.ArgumentParser(description="STEP -> GLB")
    ap.add_argument("step")
    ap.add_argument("-o", "--out", default="model.glb")
    ap.add_argument("--deflection", type=float, default=1.0, help="линейное отклонение, мм")
    ap.add_argument("--angular", type=float, default=0.35, help="угловое отклонение, рад")
    args = ap.parse_args()

    t0 = time.time()
    parts, ncolored = read_step(args.step)
    print("деталей: %d, солидов: %d, раскрашенных солидов в STEP: %d (%.1f с)" %
          (len(parts), sum(len(p["solids"]) for p in parts), ncolored, time.time() - t0))
    glb, tris = build_glb(parts, args.deflection, args.angular)
    with open(args.out, "wb") as f:
        f.write(glb)
    print("треугольников: %d, GLB: %.1f МБ -> %s (%.1f с)" %
          (tris, len(glb) / 1e6, args.out, time.time() - t0))


if __name__ == "__main__":
    main()
