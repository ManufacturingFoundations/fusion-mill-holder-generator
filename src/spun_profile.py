# 生 STEP から、移動も回転もせずにスパン回転軸と上側包絡 (z, r) を求める。
# 単位は mm。Fusion のホルダー JSON はここでは作らない。

from __future__ import annotations

import math
import os
import shutil
import tempfile
import time
from pathlib import Path

import numpy as np
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepGProp import BRepGProp
from OCP.BRepLProp import BRepLProp_SLProps
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import (
    GeomAbs_BezierSurface,
    GeomAbs_BSplineSurface,
    GeomAbs_Circle,
    GeomAbs_Cone,
    GeomAbs_Cylinder,
    GeomAbs_Plane,
    GeomAbs_SurfaceOfRevolution,
    GeomAbs_Torus,
)
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_ON, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt2d

MIN_RADIUS_MM = 3.0
ANGLE_TOL_DEG = 0.5
AXIS_DIST_TOL_MM = 0.1
Z_MERGE_MM = 1.0e-4
VERTICAL_MM = 1.0e-5
STEP_EPS_MM = 1.0e-3
STEP_DR_MM = 0.05
STEP_FLAT_MM = 0.05
STEP_FLAT_TOL_MM = 0.08
REFINE_MIN_MM = 0.05
OUTWARD_TOL_MM = 0.02
MESH_LINEAR_MM = 0.02
MESH_ANGULAR_RAD = 0.1
CHORD_TOL_MM = 0.002
AREA_RATIO_MIN = 0.15
SPAN_RATIO_MIN = 0.20
OVERHANG_FIX_MM = 0.005
MESH_TRIES = ((0.02, 0.1), (0.05, 0.2), (0.1, 0.35))
UV_GRID = 17
HEAVY_FACE_TRIS = 20000
PROBE_MESH = (0.05, 0.2)
SPLINE_GAP_MM = 0.005
FACE_BBOX_MARGIN_MM = 0.2
MESH_BBOX_MARGIN_MM = 1.0
FALLBACK_RADIUS_GUARD_MM = 2.0
try:
    from OCP.BRepTopAdaptor import BRepTopAdaptor_FClass2d
except ImportError:
    BRepTopAdaptor_FClass2d = None


def _xyz(point):
    return np.array((point.X(), point.Y(), point.Z()), dtype=float)


def _unit(vector):
    length = float(np.linalg.norm(vector))
    if length < 1.0e-15:
        return None
    return vector / length


def _align_axis(axis):
    # 符号の曖昧さを消す。最大絶対値の成分を正にする。
    axis = _unit(np.asarray(axis, dtype=float))
    if axis is None:
        return None
    index = int(np.argmax(np.abs(axis)))
    if axis[index] < 0.0:
        axis = -axis
    return axis


def _foot(origin, axis):
    return origin - float(np.dot(origin, axis)) * axis


def _read_step_file(path):
    # 読み込み前に mm を指定する。形状の位置と向きは変えない。
    Interface_Static.SetCVal_s("xstep.cascade.unit", "MM")
    reader = STEPControl_Reader()
    status = reader.ReadFile(str(path))
    if status != IFSelect_RetDone:
        raise RuntimeError("STEP を読めません")
    if reader.TransferRoots() <= 0:
        raise RuntimeError("STEP の転送に失敗しました")
    shape = reader.OneShape()
    if shape.IsNull():
        raise RuntimeError("STEP に形状がありません")
    return shape


def _ascii_temp_copy(path):
    path = Path(path)
    suffix = path.suffix if path.suffix.isascii() else ".stp"
    folder = Path(tempfile.gettempdir())
    if not str(folder).isascii():
        folder = Path(r"C:\Windows\Temp")
    folder.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix="holder_", suffix=suffix, dir=str(folder))
    os.close(handle)
    shutil.copy2(path, name)
    return Path(name)


def read_step(path):
    path = Path(path)
    temp = None
    try:
        source = path
        if not str(path).isascii():
            temp = _ascii_temp_copy(path)
            source = temp
        try:
            return _read_step_file(source)
        except Exception:
            if temp is not None:
                raise
            temp = _ascii_temp_copy(path)
            return _read_step_file(temp)
    finally:
        if temp is not None:
            try:
                temp.unlink()
            except OSError:
                pass


def _count(shape, kind):
    explorer = TopExp_Explorer(shape, kind)
    count = 0
    while explorer.More():
        count += 1
        explorer.Next()
    return count


def topology_counts(shape):
    solids = _count(shape, TopAbs_SOLID)
    shells = _count(shape, TopAbs_SHELL)
    faces = _count(shape, TopAbs_FACE)
    shell_faces = 0
    shell_explorer = TopExp_Explorer(shape, TopAbs_SHELL)
    while shell_explorer.More():
        shell_faces += _count(shell_explorer.Current(), TopAbs_FACE)
        shell_explorer.Next()
    free_faces = max(0, faces - shell_faces)
    return {
        "solids": solids,
        "shells": shells,
        "free_faces": free_faces,
        "faces": faces,
        "shells_or_surfaces": shells + free_faces,
    }


def _face_area(face):
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    return float(props.Mass())


def _cone_max_radius(adaptor, axis_origin, axis_dir):
    radii = []
    u0, u1 = adaptor.FirstUParameter(), adaptor.LastUParameter()
    v0, v1 = adaptor.FirstVParameter(), adaptor.LastVParameter()
    for u in (u0, 0.5 * (u0 + u1), u1):
        for v in (v0, 0.5 * (v0 + v1), v1):
            point = _xyz(adaptor.Value(u, v))
            delta = point - axis_origin
            radial = delta - float(np.dot(delta, axis_dir)) * axis_dir
            radii.append(float(np.linalg.norm(radial)))
    return max(radii) if radii else 0.0


def _sample_axis_radius(adaptor, origin, direction):
    return _cone_max_radius(adaptor, origin, direction)


def _face_axis_span(adaptor, direction):
    u0, u1 = adaptor.FirstUParameter(), adaptor.LastUParameter()
    v0, v1 = adaptor.FirstVParameter(), adaptor.LastVParameter()
    values = []
    for u in (u0, 0.5 * (u0 + u1), u1):
        for v in (v0, 0.5 * (v0 + v1), v1):
            values.append(float(np.dot(_xyz(adaptor.Value(u, v)), direction)))
    return max(values) - min(values) if values else 0.0


def total_surface_area(shape):
    total = 0.0
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face(explorer.Current())
        explorer.Next()
        area = _face_area(face)
        if area > 0.0:
            total += area
    return total


def collect_revolved_faces(shape):
    found = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face(explorer.Current())
        explorer.Next()
        adaptor = BRepAdaptor_Surface(face)
        kind = adaptor.GetType()
        if kind not in (GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Torus, GeomAbs_SurfaceOfRevolution):
            continue
        if kind == GeomAbs_Cylinder:
            primitive = adaptor.Cylinder()
            radius = float(primitive.Radius())
            axis = primitive.Axis()
        elif kind == GeomAbs_Cone:
            primitive = adaptor.Cone()
            radius = None
            axis = primitive.Axis()
        elif kind == GeomAbs_Torus:
            primitive = adaptor.Torus()
            radius = float(primitive.MajorRadius())
            axis = primitive.Axis()
        else:
            axis = adaptor.AxeOfRevolution()
            radius = None
        direction = _align_axis(_xyz(axis.Direction()))
        origin = _xyz(axis.Location())
        if direction is None:
            continue
        if radius is None:
            radius = _sample_axis_radius(adaptor, origin, direction)
        if radius < MIN_RADIUS_MM:
            continue
        area = _face_area(face)
        if area <= 0.0:
            continue
        found.append({
            "origin": origin,
            "axis": direction,
            "foot": _foot(origin, direction),
            "radius": radius,
            "area": area,
            "weight": area,
            "span": _face_axis_span(adaptor, direction),
        })
    return found


def collect_circle_edges(shape):
    found = []
    explorer = TopExp_Explorer(shape, TopAbs_EDGE)
    while explorer.More():
        edge = TopoDS.Edge(explorer.Current())
        explorer.Next()
        adaptor = BRepAdaptor_Curve(edge)
        if adaptor.GetType() != GeomAbs_Circle:
            continue
        circle = adaptor.Circle()
        radius = float(circle.Radius())
        if radius < MIN_RADIUS_MM:
            continue
        axis = circle.Axis()
        direction = _align_axis(_xyz(axis.Direction()))
        origin = _xyz(axis.Location())
        if direction is None:
            continue
        angle = abs(float(adaptor.LastParameter() - adaptor.FirstParameter()))
        arc = radius * angle
        if arc <= 0.0:
            continue
        found.append({
            "origin": origin,
            "axis": direction,
            "foot": _foot(origin, direction),
            "radius": radius,
            "area": arc,
            "weight": arc,
            "span": 0.0,
        })
    return found


def _same_axis(left, right):
    cosine = float(np.clip(np.dot(left["axis"], right["axis"]), -1.0, 1.0))
    angle = math.degrees(math.acos(cosine))
    if angle > ANGLE_TOL_DEG:
        return False
    delta = right["foot"] - left["foot"]
    gap = delta - float(np.dot(delta, left["axis"])) * left["axis"]
    return float(np.linalg.norm(gap)) <= AXIS_DIST_TOL_MM


def fit_axis(revolved):
    if not revolved:
        return None
    ordered = sorted(revolved, key=lambda item: item["area"], reverse=True)
    clusters = []
    for item in ordered:
        placed = False
        for cluster in clusters:
            if _same_axis(cluster[0], item):
                cluster.append(item)
                placed = True
                break
        if not placed:
            clusters.append([item])
    best = max(clusters, key=lambda cluster: sum(item["weight"] for item in cluster))
    total = sum(item["weight"] for item in revolved)
    best_weight = sum(item["weight"] for item in best)
    axis = _align_axis(sum(item["weight"] * item["axis"] for item in best))
    feet = []
    weight = 0.0
    span = 0.0
    for item in best:
        feet.append(item["weight"] * _foot(item["origin"], axis))
        weight += item["weight"]
        span = max(span, float(item.get("span", 0.0)))
    origin = sum(feet) / weight
    centers = [float(np.dot(item["origin"], axis)) for item in best]
    if centers:
        span = max(span, max(centers) - min(centers))
    return {
        "origin": origin,
        "axis": axis,
        "confidence": 0.0 if total <= 0.0 else best_weight / total,
        "weight": best_weight,
        "span": span,
        "method": "analytic",
        "warning": "",
    }


def _add_edge(edges, p0, p1):
    edges.append((np.asarray(p0, dtype=float), np.asarray(p1, dtype=float)))


def _edge_ends(edges):
    array = np.asarray(edges, dtype=float)
    if array.size == 0:
        empty = np.empty((0, 3), dtype=float)
        return empty, empty
    if array.ndim == 2:
        array = array.reshape((-1, 2, 3))
    return array[:, 0], array[:, 1]


def _unique_edges(p0, p1):
    if len(p0) == 0:
        return np.empty((0, 2, 3), dtype=float)
    q0 = np.round(p0, 5)
    q1 = np.round(p1, 5)
    swap = np.zeros(len(q0), dtype=bool)
    decided = np.zeros(len(q0), dtype=bool)
    for axis in range(3):
        greater = q0[:, axis] > q1[:, axis]
        less = q0[:, axis] < q1[:, axis]
        swap |= (~decided) & greater
        decided |= greater | less
    first = np.where(swap[:, None], q1, q0)
    second = np.where(swap[:, None], q0, q1)
    keys = np.concatenate((first, second), axis=1)
    _, index = np.unique(keys, axis=0, return_index=True)
    index.sort()
    return np.stack((p0[index], p1[index]), axis=1)


def _missing_triangulation(shape):
    missing = 0
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face(explorer.Current())
        explorer.Next()
        location = face.Location()
        if BRep_Tool.Triangulation_s(face, location) is None:
            missing += 1
    return missing


def _face_bounds(face, margin):
    box = Bnd_Box()
    BRepBndLib.Add_s(face, box, True)
    if box.IsVoid():
        return None
    return (
        float(box.GetXMin()) - margin,
        float(box.GetYMin()) - margin,
        float(box.GetZMin()) - margin,
        float(box.GetXMax()) + margin,
        float(box.GetYMax()) + margin,
        float(box.GetZMax()) + margin,
    )


def _array_bounds(points, margin):
    low = points.min(axis=0) - margin
    high = points.max(axis=0) + margin
    return (float(low[0]), float(low[1]), float(low[2]), float(high[0]), float(high[1]), float(high[2]))


def _inside_bounds(point, bounds):
    if bounds is None:
        return True
    return (
        bounds[0] <= point[0] <= bounds[3]
        and bounds[1] <= point[1] <= bounds[4]
        and bounds[2] <= point[2] <= bounds[5]
    )


def _make_face_classifier(face):
    # OCCT の FClass2d。この OCP ビルドに無いときは FaceClassifier が同じ判定をする。
    if BRepTopAdaptor_FClass2d is not None:
        return BRepTopAdaptor_FClass2d(face, 1.0e-6)
    return BRepClass_FaceClassifier()


def _uv_inside_face(classifier, face, u, v):
    point = gp_Pnt2d(u, v)
    if BRepTopAdaptor_FClass2d is not None and isinstance(classifier, BRepTopAdaptor_FClass2d):
        state = classifier.Perform(point)
    else:
        classifier.Perform(face, point, 1.0e-6)
        state = classifier.State()
    return state == TopAbs_IN or state == TopAbs_ON


def _sample_face_grid(face, vertices, edges, mesh_bounds=None, mesh_center=None, mesh_radius=None):
    adaptor = BRepAdaptor_Surface(face)
    umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
    transform = face.Location().Transformation()
    face_bounds = _face_bounds(face, FACE_BBOX_MARGIN_MM)
    classifier = _make_face_classifier(face)
    grid = []
    for iu in range(UV_GRID):
        row = []
        u = umin + (umax - umin) * iu / (UV_GRID - 1)
        for iv in range(UV_GRID):
            v = vmin + (vmax - vmin) * iv / (UV_GRID - 1)
            if not _uv_inside_face(classifier, face, u, v):
                row.append(None)
                continue
            point = _xyz(adaptor.Value(u, v).Transformed(transform))
            if not _inside_bounds(point, face_bounds) or not _inside_bounds(point, mesh_bounds):
                row.append(None)
                continue
            if mesh_center is not None and mesh_radius is not None:
                if float(np.linalg.norm(point - mesh_center)) > mesh_radius + FALLBACK_RADIUS_GUARD_MM:
                    row.append(None)
                    continue
            row.append(point)
            vertices.append(point)
        grid.append(row)
    for iu in range(UV_GRID):
        for iv in range(UV_GRID):
            here = grid[iu][iv]
            if here is None:
                continue
            if iu + 1 < UV_GRID and grid[iu + 1][iv] is not None:
                _add_edge(edges, here, grid[iu + 1][iv])
            if iv + 1 < UV_GRID and grid[iu][iv + 1] is not None:
                _add_edge(edges, here, grid[iu][iv + 1])


def _shape_faces(shape):
    faces = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        faces.append(TopoDS.Face(explorer.Current()))
        explorer.Next()
    return faces


def _face_triangles(face):
    triangulation = BRep_Tool.Triangulation_s(face, face.Location())
    if triangulation is None:
        return 0
    return int(triangulation.NbTriangles())


def _is_spline_face(face):
    kind = BRepAdaptor_Surface(face).GetType()
    return kind == GeomAbs_BSplineSurface or kind == GeomAbs_BezierSurface


def _mesh_face(face, linear, angular):
    BRepTools.Clean_s(face)
    BRepMesh_IncrementalMesh(face, linear, False, angular, True).Perform()


def _face_nodes(face):
    location = face.Location()
    triangulation = BRep_Tool.Triangulation_s(face, location)
    if triangulation is None:
        return np.empty((0, 3), dtype=float)
    transform = location.Transformation()
    nodes = np.empty((triangulation.NbNodes(), 3), dtype=float)
    for index in range(1, triangulation.NbNodes() + 1):
        point = triangulation.Node(index).Transformed(transform)
        nodes[index - 1, 0] = point.X()
        nodes[index - 1, 1] = point.Y()
        nodes[index - 1, 2] = point.Z()
    return nodes


def _face_mesh_arrays(face):
    location = face.Location()
    triangulation = BRep_Tool.Triangulation_s(face, location)
    if triangulation is None:
        return None, None
    nodes = _face_nodes(face)
    triangles = np.empty((triangulation.NbTriangles(), 3), dtype=np.int32)
    for index in range(1, triangulation.NbTriangles() + 1):
        i1, i2, i3 = triangulation.Triangle(index).Get()
        triangles[index - 1] = (i1 - 1, i2 - 1, i3 - 1)
    return nodes, triangles


def _on_face_samples(face, nu=64, nv=128):
    adaptor = BRepAdaptor_Surface(face)
    umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
    transform = face.Location().Transformation()
    points = []
    for iu in range(nu):
        u = umin + (umax - umin) * iu / (nu - 1)
        for iv in range(nv):
            v = vmin + (vmax - vmin) * iv / (nv - 1)
            state = BRepClass_FaceClassifier(face, gp_Pnt2d(u, v), 1.0e-6).State()
            if state != TopAbs_IN and state != TopAbs_ON:
                continue
            point = adaptor.Value(u, v).Transformed(transform)
            points.append((point.X(), point.Y(), point.Z()))
    if not points:
        return np.empty((0, 3), dtype=float)
    return np.asarray(points, dtype=float)


def _face_mesh_gap(face, origin, axis):
    nodes = _face_nodes(face)
    samples = _on_face_samples(face)
    if len(nodes) == 0 or len(samples) == 0:
        return 1.0e9
    delta = nodes - origin
    z = delta @ axis
    radius = np.linalg.norm(delta - z[:, None] * axis, axis=1)
    bins = 240
    z0 = float(z.min())
    z1 = float(z.max())
    width = max((z1 - z0) / bins, 1.0e-9)
    index = np.clip(((z - z0) / width).astype(int), 0, bins - 1)
    outer = np.full(bins, -np.inf)
    np.maximum.at(outer, index, radius)
    sample_delta = samples - origin
    sample_z = sample_delta @ axis
    sample_r = np.linalg.norm(sample_delta - sample_z[:, None] * axis, axis=1)
    sample_bin = np.clip(((sample_z - z0) / width).astype(int), 0, bins - 1)
    local = outer[sample_bin]
    local = np.maximum(local, outer[np.clip(sample_bin - 1, 0, bins - 1)])
    local = np.maximum(local, outer[np.clip(sample_bin + 1, 0, bins - 1)])
    known = np.isfinite(local)
    if not np.any(known):
        return 1.0e9
    return float(np.max(sample_r[known] - local[known]))


def _mesh_with_tries(shape):
    missing = None
    used = MESH_TRIES[0]
    for linear, angular in MESH_TRIES:
        mesher = BRepMesh_IncrementalMesh(shape, linear, False, angular, True)
        mesher.Perform()
        used = (linear, angular)
        missing = _missing_triangulation(shape)
        if missing == 0:
            break
    return used, missing


def _prepare_mesh(shape):
    # まず粗く張り、1面の三角形が異常に多いときだけ重い面を選んで細かくする。
    faces = _shape_faces(shape)
    probe = BRepMesh_IncrementalMesh(shape, PROBE_MESH[0], False, PROBE_MESH[1], True)
    probe.Perform()
    missing = _missing_triangulation(shape)
    max_tris = 0
    for face in faces:
        max_tris = max(max_tris, _face_triangles(face))
    if missing or max_tris < HEAVY_FACE_TRIS:
        BRepTools.Clean_s(shape)
        return _mesh_with_tries(shape)

    blocks = [_face_nodes(face) for face in faces]
    blocks = [block for block in blocks if len(block)]
    axis_fit = estimate_axis(shape, np.vstack(blocks))
    origin = axis_fit["origin"]
    axis = axis_fit["axis"]
    for face in faces:
        triangles = _face_triangles(face)
        if (not _is_spline_face(face)) or triangles < HEAVY_FACE_TRIS:
            _mesh_face(face, MESH_LINEAR_MM, MESH_ANGULAR_RAD)
            continue
        if _face_mesh_gap(face, origin, axis) > SPLINE_GAP_MM:
            _mesh_face(face, MESH_LINEAR_MM, MESH_ANGULAR_RAD)
    missing = _missing_triangulation(shape)
    if missing:
        BRepTools.Clean_s(shape)
        return _mesh_with_tries(shape)
    return (MESH_LINEAR_MM, MESH_ANGULAR_RAD), missing


def mesh_shape(shape):
    used, missing = _prepare_mesh(shape)
    node_blocks = []
    triangle_blocks = []
    offset = 0
    missing_faces = []
    for face in _shape_faces(shape):
        nodes, triangles = _face_mesh_arrays(face)
        if nodes is None:
            missing_faces.append(face)
            continue
        node_blocks.append(nodes)
        triangle_blocks.append(triangles + offset)
        offset += len(nodes)
    mesh_bounds = None
    mesh_center = None
    mesh_radius = None
    if node_blocks:
        good = np.vstack(node_blocks)
        mesh_bounds = _array_bounds(good, MESH_BBOX_MARGIN_MM)
        mesh_center = good.mean(axis=0)
        mesh_radius = float(np.max(np.linalg.norm(good - mesh_center, axis=1)))
    fallback_vertices = []
    fallback_edges = []
    fallback_faces = 0
    raw_edges = 0
    for face in missing_faces:
        before = len(fallback_edges)
        _sample_face_grid(
            face,
            fallback_vertices,
            fallback_edges,
            mesh_bounds,
            mesh_center,
            mesh_radius,
        )
        raw_edges += len(fallback_edges) - before
        fallback_faces += 1
    if node_blocks:
        raw_edges += 3 * sum(len(block) for block in triangle_blocks)
    if not node_blocks and not fallback_vertices:
        raise RuntimeError("メッシュ頂点がありません")
    vertices = []
    edge_p0 = []
    edge_p1 = []
    if node_blocks:
        nodes = np.vstack(node_blocks)
        triangles = np.vstack(triangle_blocks)
        pairs = np.vstack((triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]))
        pairs.sort(axis=1)
        pairs = np.unique(pairs, axis=0)
        vertices.append(nodes)
        edge_p0.append(nodes[pairs[:, 0]])
        edge_p1.append(nodes[pairs[:, 1]])
    if fallback_vertices:
        vertices.append(np.asarray(fallback_vertices, dtype=float))
        if fallback_edges:
            edge_p0.append(np.asarray([edge[0] for edge in fallback_edges], dtype=float))
            edge_p1.append(np.asarray([edge[1] for edge in fallback_edges], dtype=float))
    stats = {
        "missing_before_fallback": 0 if missing is None else missing,
        "fallback_faces": fallback_faces,
        "mesh_linear": used[0],
        "mesh_angular": used[1],
        "raw_edges": raw_edges,
    }
    if edge_p0:
        edges = _unique_edges(np.vstack(edge_p0), np.vstack(edge_p1))
    else:
        edges = np.empty((0, 2, 3), dtype=float)
    return np.vstack(vertices), edges, stats


def pca_axis(vertices):
    center = vertices.mean(axis=0)
    centered = vertices - center
    covariance = centered.T @ centered
    values, vectors = np.linalg.eigh(covariance)
    axis = _align_axis(vectors[:, int(np.argmax(values))])
    return {
        "origin": center,
        "axis": axis,
        "confidence": 0.0,
        "weight": 0.0,
        "span": 0.0,
        "method": "pca",
        "warning": "解析回転面も円弧も法線交差も使えないので PCA 主軸を使いました",
    }


def _model_length(vertices):
    extent = vertices.max(axis=0) - vertices.min(axis=0)
    return float(np.max(extent))


def _sample_normals(shape, limit=2500):
    points = []
    normals = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    faces = []
    while explorer.More():
        faces.append(TopoDS.Face(explorer.Current()))
        explorer.Next()
    if not faces:
        return np.empty((0, 3)), np.empty((0, 3))
    step = max(1, len(faces) // 80)
    for face in faces[::step]:
        adaptor = BRepAdaptor_Surface(face)
        if adaptor.GetType() == GeomAbs_Plane:
            continue
        transform = face.Location().Transformation()
        umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
        for u in np.linspace(umin, umax, 5):
            for v in np.linspace(vmin, vmax, 5):
                props = BRepLProp_SLProps(adaptor, float(u), float(v), 1, 1.0e-6)
                if not props.IsNormalDefined():
                    continue
                point = adaptor.Value(float(u), float(v)).Transformed(transform)
                normal = props.Normal().Transformed(transform)
                direction = _unit(_xyz(normal))
                if direction is None:
                    continue
                points.append(_xyz(point))
                normals.append(direction)
                if len(points) >= limit:
                    return np.asarray(points), np.asarray(normals)
    return np.asarray(points), np.asarray(normals)


def _plucker_from_solution(solution):
    raw = _unit(solution[:3])
    direction = _align_axis(solution[:3])
    if direction is None or raw is None:
        return None
    moment = solution[3:]
    if float(np.dot(raw, direction)) < 0.0:
        moment = -moment
    moment = moment - float(np.dot(moment, direction)) * direction
    origin = np.cross(direction, moment)
    moment = np.cross(origin, direction)
    return direction, moment, origin


def _solve_plucker(rows, weights):
    weighted = rows * np.sqrt(np.maximum(weights, 0.0))[:, None]
    _, _, vt = np.linalg.svd(weighted, full_matrices=False)
    return _plucker_from_solution(vt[-1])


def fit_plucker(shape):
    points, normals = _sample_normals(shape)
    if len(points) < 12:
        return None
    rows = np.hstack((np.cross(points, normals), normals))
    seeds = [np.ones(len(rows))]
    best = None
    for seed in seeds:
        weights = seed
        solved = None
        for _ in range(10):
            try:
                solved = _solve_plucker(rows, weights)
            except np.linalg.LinAlgError:
                solved = None
                break
            if solved is None:
                break
            direction, moment, origin = solved
            residual = np.abs(rows @ np.concatenate((direction, moment)))
            median = float(np.median(residual))
            sigma = 1.4826 * float(np.median(np.abs(residual - median))) + 1.0e-6
            scaled = residual / (4.685 * sigma)
            weights = np.where(scaled < 1.0, (1.0 - scaled * scaled) ** 2, 0.0)
            if float(np.sum(weights > 0.0)) < 12:
                break
        if solved is None:
            continue
        direction, moment, origin = solved
        residual = np.abs(rows @ np.concatenate((direction, moment)))
        inlier_mask = residual <= 0.2
        inlier = float(np.mean(inlier_mask))
        median = float(np.median(residual[inlier_mask])) if np.any(inlier_mask) else float(np.median(residual))
        z = (points - origin) @ direction
        span = float(z.max() - z.min()) if len(z) else 0.0
        candidate = {
            "origin": origin,
            "axis": direction,
            "confidence": inlier,
            "weight": inlier,
            "span": span,
            "method": "normal_plucker",
            "warning": "",
            "residual": median,
        }
        if best is None or (candidate["residual"], -candidate["confidence"]) < (best["residual"], -best["confidence"]):
            best = candidate
    if best is None or best["confidence"] < 0.35 or best["residual"] > 0.2:
        return None
    return best


def symmetry_score(vertices, origin, axis):
    delta = vertices - origin
    z = delta @ axis
    radial = delta - z[:, None] * axis
    radius = np.linalg.norm(radial, axis=1)
    if len(radius) < 8:
        return 0.0
    first, second = _basis(axis)
    angle = np.arctan2(radial @ second, radial @ first)
    z0, z1 = float(z.min()), float(z.max())
    if z1 - z0 < 1.0e-6:
        return 0.0
    bins = 12
    sectors = 8
    filled = 0
    total = 0
    for index in range(bins):
        low = z0 + (z1 - z0) * index / bins
        high = z0 + (z1 - z0) * (index + 1) / bins
        mask = (z >= low) & (z <= high)
        if not np.any(mask):
            continue
        local_r = radius[mask]
        outer = local_r >= 0.85 * float(local_r.max())
        if not np.any(outer):
            continue
        local_angle = angle[mask][outer]
        sector = np.floor((local_angle + math.pi) / (2.0 * math.pi) * sectors).astype(int)
        sector = np.clip(sector, 0, sectors - 1)
        filled += len(set(sector.tolist()))
        total += sectors
    return 0.0 if total == 0 else filled / total


def _axis_angle(left, right):
    cosine = float(np.clip(abs(np.dot(left, right)), -1.0, 1.0))
    return math.degrees(math.acos(cosine))


def estimate_axis(shape, vertices):
    warnings = []
    model_length = _model_length(vertices)
    total_area = total_surface_area(shape)
    candidates = []

    revolved = collect_revolved_faces(shape)
    analytic = fit_axis(revolved) if revolved else None
    if analytic is not None:
        analytic["method"] = "analytic"
        area_ratio = 0.0 if total_area <= 0.0 else analytic["weight"] / total_area
        span_ratio = 0.0 if model_length <= 0.0 else analytic["span"] / model_length
        analytic["area_ratio"] = area_ratio
        analytic["span_ratio"] = span_ratio
        candidates.append(analytic)
        if area_ratio >= AREA_RATIO_MIN and span_ratio >= SPAN_RATIO_MIN:
            chosen = analytic
        else:
            chosen = None
            warnings.append("解析回転面の面積または軸方向スパンが不足しています")
    else:
        chosen = None

    circles = collect_circle_edges(shape)
    circle_fit = fit_axis(circles) if circles else None
    if circle_fit is not None:
        circle_fit["method"] = "circle_edge"
        circle_fit["area_ratio"] = 0.0
        circle_fit["span_ratio"] = 0.0 if model_length <= 0.0 else circle_fit["span"] / model_length
        candidates.append(circle_fit)
        if chosen is None and circle_fit["span_ratio"] >= SPAN_RATIO_MIN and circle_fit["weight"] >= 2.0 * math.pi * MIN_RADIUS_MM:
            chosen = circle_fit

    plucker = fit_plucker(shape)
    if plucker is not None:
        plucker["area_ratio"] = 0.0
        plucker["span_ratio"] = 0.0 if model_length <= 0.0 else plucker["span"] / model_length
        candidates.append(plucker)
        if chosen is None and plucker["confidence"] >= 0.45 and plucker["span_ratio"] >= SPAN_RATIO_MIN and plucker.get("residual", 1.0) <= 0.2:
            chosen = plucker

    if chosen is None:
        chosen = pca_axis(vertices)
        chosen["area_ratio"] = 0.0
        chosen["span_ratio"] = 0.0
        warnings.append(chosen["warning"])

    symmetry = symmetry_score(vertices, chosen["origin"], chosen["axis"])
    chosen["symmetry"] = symmetry
    if symmetry < 0.45:
        warnings.append("外周の回転対称性が低いです")
    chosen_symmetry = symmetry
    for candidate in candidates:
        if candidate is chosen:
            continue
        candidate_symmetry = symmetry_score(vertices, candidate["origin"], candidate["axis"])
        if candidate_symmetry + 0.05 < chosen_symmetry:
            continue
        if _axis_angle(candidate["axis"], chosen["axis"]) > 2.0:
            warnings.append("{} 候補と軸方向が一致しません".format(candidate["method"]))
            break
    chosen["warning"] = " / ".join(warnings)
    chosen["candidates"] = [
        {
            "method": item["method"],
            "confidence": item["confidence"],
            "symmetry": symmetry_score(vertices, item["origin"], item["axis"]),
        }
        for item in candidates
    ]
    return chosen


def _basis(axis):
    helper = np.array((1.0, 0.0, 0.0)) if abs(axis[0]) < 0.9 else np.array((0.0, 1.0, 0.0))
    first = _unit(np.cross(axis, helper))
    second = np.cross(axis, first)
    return first, second


def prune_inner_edges(edges, vertices, origin, axis, margin=0.05):
    # 各 Z 区間で、頂点半径の最大値より明らかに内側の辺だけを外す。
    if len(edges) == 0:
        return edges
    delta = vertices - origin
    z = delta @ axis
    radius = np.linalg.norm(delta - z[:, None] * axis, axis=1)
    z0 = float(z.min())
    z1 = float(z.max())
    if z1 - z0 < 1.0e-6:
        return edges
    bins = 240
    width = (z1 - z0) / bins
    index = np.clip(((z - z0) / width).astype(int), 0, bins - 1)
    floor = np.full(bins, -np.inf)
    np.maximum.at(floor, index, radius)
    known = np.isfinite(floor)
    if not np.any(known):
        return edges

    p0, p1 = _edge_ends(edges)
    d0 = p0 - origin
    d1 = p1 - origin
    ez0 = d0 @ axis
    ez1 = d1 @ axis
    r0 = np.linalg.norm(d0 - ez0[:, None] * axis, axis=1)
    r1 = np.linalg.norm(d1 - ez1[:, None] * axis, axis=1)
    rmax = np.maximum(r0, r1)
    b0 = np.clip(((np.minimum(ez0, ez1) - z0) / width).astype(int), 0, bins - 1)
    b1 = np.clip(((np.maximum(ez0, ez1) - z0) / width).astype(int), 0, bins - 1)
    min_floor = np.full(len(p0), np.inf)
    for bin_index in range(bins):
        if not np.isfinite(floor[bin_index]):
            continue
        span = (b0 <= bin_index) & (b1 >= bin_index)
        min_floor[span] = np.minimum(min_floor[span], floor[bin_index])
    keep = ~((rmax + margin) < min_floor)
    if int(np.count_nonzero(keep)) < 2:
        return edges
    return np.asarray(edges, dtype=float)[keep]


def _pack_edges(edges, origin, axis):
    first, second = _basis(axis)
    p0, p1 = _edge_ends(edges)
    d0 = p0 - origin
    d1 = p1 - origin
    z0 = d0 @ axis
    z1 = d1 @ axis
    u0 = d0 - z0[:, None] * axis
    u1 = d1 - z1[:, None] * axis
    pack = {
        "z0": z0,
        "z1": z1,
        "zmin": np.minimum(z0, z1),
        "zmax": np.maximum(z0, z1),
        "x0": u0 @ first,
        "y0": u0 @ second,
        "x1": u1 @ first,
        "y1": u1 @ second,
    }
    pack["vertical"] = np.abs(z1 - z0) < VERTICAL_MM
    pack["r0"] = np.hypot(pack["x0"], pack["y0"])
    pack["r1"] = np.hypot(pack["x1"], pack["y1"])
    dx = pack["x1"] - pack["x0"]
    dy = pack["y1"] - pack["y0"]
    pack["a"] = dx * dx + dy * dy
    pack["b"] = 2.0 * (pack["x0"] * dx + pack["y0"] * dy)
    pack["c"] = pack["x0"] * pack["x0"] + pack["y0"] * pack["y0"]
    return pack


def _radius_idx(pack, idx, z):
    if idx.size == 0:
        return np.empty(0, dtype=float)
    z0 = pack["z0"][idx]
    z1 = pack["z1"][idx]
    dz = z1 - z0
    vertical = np.abs(dz) < VERTICAL_MM
    span = np.where(vertical, 1.0, dz)
    t = np.clip((z - z0) / span, 0.0, 1.0)
    radius = np.sqrt(np.maximum(pack["a"][idx] * t * t + pack["b"][idx] * t + pack["c"][idx], 0.0))
    return np.where(vertical, np.maximum(pack["r0"][idx], pack["r1"][idx]), radius)


class _Sweep:
    # Z を増やしながら、その位置を覆う非垂直エッジだけを持つ。
    def __init__(self, pack):
        self.pack = pack
        nonvertical = np.flatnonzero(~pack["vertical"])
        self.start_order = nonvertical[np.argsort(pack["zmin"][nonvertical], kind="mergesort")]
        self.end_order = nonvertical[np.argsort(pack["zmax"][nonvertical], kind="mergesort")]
        self.i_start = 0
        self.i_end = 0
        self.active = set()
        vertical = np.flatnonzero(pack["vertical"])
        if vertical.size:
            order = np.argsort(pack["z0"][vertical], kind="mergesort")
            self.vertical = vertical[order]
            self.vertical_z = pack["z0"][self.vertical]
        else:
            self.vertical = vertical
            self.vertical_z = np.empty(0, dtype=float)

    def advance(self, z):
        pack = self.pack
        while self.i_start < len(self.start_order) and pack["zmin"][self.start_order[self.i_start]] <= z + 1.0e-9:
            self.active.add(int(self.start_order[self.i_start]))
            self.i_start += 1
        while self.i_end < len(self.end_order) and pack["zmax"][self.end_order[self.i_end]] < z - 1.0e-9:
            self.active.discard(int(self.end_order[self.i_end]))
            self.i_end += 1

    def active_idx(self):
        if not self.active:
            return np.empty(0, dtype=np.int32)
        return np.fromiter(self.active, dtype=np.int32, count=len(self.active))

    def vertical_idx(self, z):
        if self.vertical_z.size == 0:
            return np.empty(0, dtype=np.int32)
        left = int(np.searchsorted(self.vertical_z, z - 1.0e-9, side="left"))
        right = int(np.searchsorted(self.vertical_z, z + 1.0e-9, side="right"))
        return self.vertical[left:right]


def _max_radius(pack, idx, z):
    if idx.size == 0:
        return None
    return float(np.max(_radius_idx(pack, idx, z)))


def _envelope_scatter(pack, zs, side):
    # 辺ごとに覆う Z へ半径を配り、問い合わせが多いときの掃引を避ける。
    zs = np.asarray(zs, dtype=float)
    order = np.argsort(zs, kind="mergesort")
    zsort = zs[order]
    found = np.full(len(zsort), -np.inf)
    for index in range(len(pack["z0"])):
        if pack["vertical"][index]:
            if side != 0:
                continue
            z = float(pack["z0"][index])
            lo = int(np.searchsorted(zsort, z - 1.0e-9, side="left"))
            hi = int(np.searchsorted(zsort, z + 1.0e-9, side="right"))
            if hi > lo:
                found[lo:hi] = np.maximum(found[lo:hi], max(pack["r0"][index], pack["r1"][index]))
            continue
        zmin = float(pack["zmin"][index])
        zmax = float(pack["zmax"][index])
        if side < 0:
            lo = int(np.searchsorted(zsort, zmin + 1.0e-9, side="right"))
            hi = int(np.searchsorted(zsort, zmax + 1.0e-9, side="right"))
        elif side > 0:
            lo = int(np.searchsorted(zsort, zmin - 1.0e-9, side="left"))
            hi = int(np.searchsorted(zsort, zmax - 1.0e-9, side="left"))
        else:
            lo = int(np.searchsorted(zsort, zmin - 1.0e-9, side="left"))
            hi = int(np.searchsorted(zsort, zmax + 1.0e-9, side="right"))
        if hi <= lo:
            continue
        zq = zsort[lo:hi]
        z0 = float(pack["z0"][index])
        dz = float(pack["z1"][index] - pack["z0"][index])
        t = np.clip((zq - z0) / dz, 0.0, 1.0)
        radius = np.sqrt(np.maximum(pack["a"][index] * t * t + pack["b"][index] * t + pack["c"][index], 0.0))
        found[lo:hi] = np.maximum(found[lo:hi], radius)
    out = np.full(len(zs), np.nan)
    known = found > -1.0e300
    restored = np.full(len(zsort), np.nan)
    restored[known] = found[known]
    out[order] = restored
    return out


def _envelope_many(pack, zs, side):
    # 問い合わせ Z を昇順に一度だけ掃引する。
    zs = np.asarray(zs, dtype=float)
    if len(zs) >= 4000 and len(pack["z0"]) >= 20000:
        return _envelope_scatter(pack, zs, side)
    order = np.argsort(zs, kind="mergesort")
    found = np.full(len(zs), np.nan, dtype=float)
    sweep = _Sweep(pack)
    for position in order:
        z = float(zs[position])
        sweep.advance(z)
        idx = sweep.active_idx()
        if idx.size:
            zmin = pack["zmin"][idx]
            zmax = pack["zmax"][idx]
            if side < 0:
                idx = idx[(zmin < z - 1.0e-9) & (zmax >= z - 1.0e-9)]
            elif side > 0:
                idx = idx[(zmin <= z + 1.0e-9) & (zmax > z + 1.0e-9)]
        radius = _max_radius(pack, idx, z)
        if side == 0:
            vertical = _max_radius(pack, sweep.vertical_idx(z), z)
            if vertical is not None and (radius is None or vertical > radius):
                radius = vertical
        if radius is not None:
            found[position] = radius
    return found


def _cluster_values(values, tol=Z_MERGE_MM):
    # 1e-4 mm 以内の端点は同じ段としてまとめ、幅がそれ以上に伸びないようにする。
    values = np.sort(np.asarray(values, dtype=float))
    clusters = []
    if values.size == 0:
        return clusters
    start = 0
    for index in range(1, values.size + 1):
        if index == values.size or values[index] - values[start] > tol:
            clusters.append(values[start:index])
            start = index
    return clusters


def _crossings_idx(pack, idx, z0, z1):
    # 上側に近い双曲線どうしだけ交点を見る。r^2 の差は z の2次式。
    if idx.size < 2 or z1 - z0 <= 2.0e-6:
        return []
    probes = np.array((z0, 0.5 * (z0 + z1), z1), dtype=float)
    radii = np.vstack([_radius_idx(pack, idx, float(z)) for z in probes])
    score = np.max(radii, axis=0)
    keep = min(8, int(idx.size))
    pick = np.argpartition(score, -keep)[-keep:]
    lead = radii[:, pick]
    count = lead.shape[1]
    if count < 2:
        return []
    left, right = np.triu_indices(count, 1)
    delta = lead[:, left] ** 2 - lead[:, right] ** 2
    local = probes - z0
    matrix = np.column_stack((local * local, local, np.ones(3)))
    try:
        coeff = np.linalg.solve(matrix, delta)
    except np.linalg.LinAlgError:
        return []
    a, b, c = coeff
    span = z1 - z0
    found = []
    linear = np.abs(a) < 1.0e-12
    lin_ok = linear & (np.abs(b) > 1.0e-12)
    if np.any(lin_ok):
        roots = -c[lin_ok] / b[lin_ok]
        found.extend((z0 + roots[(roots > 1.0e-6) & (roots < span - 1.0e-6)]).tolist())
    disc = b * b - 4.0 * a * c
    quad = (~linear) & (disc >= 0.0)
    if np.any(quad):
        root = np.sqrt(disc[quad])
        aq = a[quad]
        bq = b[quad]
        for signed in ((-bq + root) / (2.0 * aq), (-bq - root) / (2.0 * aq)):
            found.extend((z0 + signed[(signed > 1.0e-6) & (signed < span - 1.0e-6)]).tolist())
    return found


def build_profile(edges, origin, axis):
    pack = _pack_edges(edges, origin, axis)
    clusters = _cluster_values(np.concatenate((pack["z0"], pack["z1"])))
    if len(clusters) < 2:
        raise RuntimeError("Z ステーションが足りません")

    extra = []
    sweep = _Sweep(pack)
    for index in range(len(clusters) - 1):
        z0 = float(clusters[index][-1])
        z1 = float(clusters[index + 1][0])
        sweep.advance(z0)
        if z1 - z0 <= Z_MERGE_MM:
            continue
        idx = sweep.active_idx()
        if idx.size:
            idx = idx[pack["zmax"][idx] >= z1 - 1.0e-9]
        extra.extend(_crossings_idx(pack, idx, z0, z1))
    if extra:
        clusters = _cluster_values(np.concatenate([cluster for cluster in clusters] + [np.asarray(extra, dtype=float)]))

    member_z = np.concatenate(clusters)
    unique_z, inverse = np.unique(member_z, return_inverse=True)
    here_unique = _envelope_many(pack, unique_z, 0)
    here_members = here_unique[inverse]
    starts = np.array([float(cluster[0]) for cluster in clusters], dtype=float)
    ends = np.array([float(cluster[-1]) for cluster in clusters], dtype=float)
    left = _envelope_many(pack, starts, -1)
    right = _envelope_many(pack, ends, 1)

    profile = []
    offset = 0
    for index, cluster in enumerate(clusters):
        count = len(cluster)
        window = here_members[offset:offset + count]
        offset += count
        valid = window[~np.isnan(window)]
        r_here = 0.0 if valid.size == 0 else float(np.max(valid))
        r_left = r_here if np.isnan(left[index]) else float(left[index])
        r_right = r_here if np.isnan(right[index]) else float(right[index])
        if index == 0:
            r_left = r_here
        if index == len(clusters) - 1:
            r_right = r_here
        z0 = float(cluster[0])
        z1 = float(cluster[-1])
        profile.append((z0, r_left))
        if abs(r_here - r_left) > 1.0e-6:
            profile.append((z0, r_here))
        if z1 - z0 > 1.0e-12:
            profile.append((z1, max(r_here, profile[-1][1])))
        if abs(r_right - profile[-1][1]) > 1.0e-6:
            profile.append((z1, r_right))

    profile = _refine(profile, pack)
    return profile, pack


def _sort_profile(points):
    return sorted(points, key=lambda item: item[0])


def _group_profile(profile, tol=Z_MERGE_MM):
    groups = []
    for z, radius in _sort_profile(profile):
        z = float(z)
        radius = float(radius)
        if groups and abs(z - groups[-1][0]) <= tol:
            groups[-1][1].append(radius)
            continue
        groups.append([z, [radius]])
    return groups


def _points_zr(points, origin, axis):
    delta = np.asarray(points, dtype=float) - origin
    z = delta @ axis
    radial = delta - z[:, None] * axis
    radius = np.linalg.norm(radial, axis=1)
    return z, radius


def _radius_bins(check_z, check_r, bin_mm=0.02):
    if check_z is None or len(check_z) == 0:
        return None
    keys = np.floor(np.asarray(check_z, dtype=float) / bin_mm).astype(np.int64)
    radii = np.asarray(check_r, dtype=float)
    order = np.argsort(keys, kind="mergesort")
    keys = keys[order]
    radii = radii[order]
    unique, start = np.unique(keys, return_index=True)
    maxima = np.maximum.reduceat(radii, start)
    return unique, maxima, float(bin_mm)


def _window_max_radius(bins, z, direction, window_mm=0.08):
    if bins is None:
        return None
    keys, maxima, bin_mm = bins
    if direction < 0:
        lo = z - window_mm
        hi = z - STEP_EPS_MM
    elif direction > 0:
        lo = z + STEP_EPS_MM
        hi = z + window_mm
    else:
        lo = z - Z_MERGE_MM
        hi = z + Z_MERGE_MM
    left = int(np.searchsorted(keys, np.floor(lo / bin_mm), side="left"))
    right = int(np.searchsorted(keys, np.floor(hi / bin_mm), side="right"))
    if right <= left:
        return None
    return float(np.max(maxima[left:right]))


def _refine_step_z(pack, z, r_before, r_after, z_min, z_max):
    # 候補 Z が面から少し外れると、段差の直後に大径が残る。大径が終わる Z へ寄せる。
    start = max(z_min, z - 0.03)
    stop = min(z_max, z + 0.03)
    if stop - start < STEP_EPS_MM:
        return z
    probes = np.arange(start, stop + 0.5 * STEP_EPS_MM, STEP_EPS_MM)
    radii = _envelope_many(pack, probes, 0)
    chosen = z
    if r_before >= r_after:
        limit = r_before - STEP_DR_MM
        for probe, radius in zip(probes, radii):
            if not np.isnan(radius) and float(radius) >= limit:
                chosen = float(probe)
    else:
        limit = r_after - STEP_DR_MM
        for probe, radius in zip(probes, radii):
            if not np.isnan(radius) and float(radius) >= limit:
                return float(probe)
    return chosen


def _restore_vertical_steps(profile, pack, guide_pack=None):
    # 段差の Z では直前と直後の最大半径を両方残し、同じ Z の重複点は捨てる。
    # 段差の半径は、内側辺を残した全辺の上側包絡で測る。
    groups = _group_profile(profile)
    if not groups:
        return []
    measure = pack if guide_pack is None else guide_pack
    z_all = np.concatenate((measure["z0"], measure["z1"]))
    z_min = float(np.min(z_all))
    z_max = float(np.max(z_all))
    dz = np.abs(measure["z1"] - measure["z0"])
    dr = np.abs(measure["r1"] - measure["r0"])
    jumped = (dr > STEP_DR_MM) & (dz < 0.30)
    candidate_z = []
    if np.any(measure["vertical"]):
        candidate_z.extend(measure["z0"][measure["vertical"]].tolist())
    if np.any(jumped):
        candidate_z.extend(measure["z0"][jumped].tolist())
        candidate_z.extend(measure["z1"][jumped].tolist())
    for index in range(len(profile) - 1):
        if abs(profile[index + 1][1] - profile[index][1]) > STEP_DR_MM:
            candidate_z.append(float(profile[index][0]))
            candidate_z.append(float(profile[index + 1][0]))
    if not candidate_z:
        return [(group[0], max(group[1])) for group in groups]
    stations = np.array(
        [float(cluster[-1]) for cluster in _cluster_values(np.asarray(candidate_z, dtype=float), STEP_EPS_MM)],
        dtype=float,
    )
    before = np.clip(stations - STEP_EPS_MM, z_min, z_max)
    after = np.clip(stations + STEP_EPS_MM, z_min, z_max)
    far_before = np.clip(stations - STEP_FLAT_MM, z_min, z_max)
    far_after = np.clip(stations + STEP_FLAT_MM, z_min, z_max)
    radius_before = _envelope_many(measure, before, 0)
    radius_after = _envelope_many(measure, after, 0)
    radius_far_before = _envelope_many(measure, far_before, 0)
    radius_far_after = _envelope_many(measure, far_after, 0)
    guide_radius = None
    if guide_pack is not None:
        guide_radius = _envelope_many(measure, np.array([group[0] for group in groups], dtype=float), 0)
    step_at = {}
    for z, z_before, z_after, r_before, r_after, r_far_before, r_far_after in zip(
        stations, before, after, radius_before, radius_after, radius_far_before, radius_far_after
    ):
        if abs(float(z_after) - float(z_before)) <= 1.0e-9:
            continue
        if np.isnan(r_before) or np.isnan(r_after):
            continue
        r_before = float(r_before)
        r_after = float(r_after)
        jump = abs(r_before - r_after)
        if jump <= STEP_DR_MM:
            continue
        # テーパやフィレットの細かい半径変化は段差にしない。両側が平坦なときだけ 90 度段差とする。
        if not np.isnan(r_far_before) and abs(float(r_far_before) - r_before) > STEP_FLAT_TOL_MM and jump < 1.0:
            continue
        if not np.isnan(r_far_after) and abs(float(r_far_after) - r_after) > STEP_FLAT_TOL_MM and jump < 1.0:
            continue
        step_z = _refine_step_z(measure, float(z), r_before, r_after, z_min, z_max)
        step_at[step_z] = (r_before, r_after)

    def step_radii(z, radii):
        chosen = None
        chosen_z = None
        for step_z, pair in step_at.items():
            if abs(step_z - z) <= 0.01:
                chosen = pair
                chosen_z = step_z
                break
        if chosen is None:
            return None
        r_before, r_after = chosen
        peak = max(radii) if radii else max(r_before, r_after)
        if r_before >= r_after:
            r_before = max(r_before, peak)
        else:
            r_after = max(r_after, peak)
        if abs(r_before - r_after) <= STEP_DR_MM:
            return None
        return chosen_z, r_before, r_after

    merged = []
    used_steps = set()
    group_index = 0
    station_index = 0
    ordered_steps = sorted(step_at)
    guide_at = {}
    if guide_radius is not None:
        for group, radius in zip(groups, guide_radius):
            if not np.isnan(radius):
                guide_at[group[0]] = float(radius)
    while group_index < len(groups) or station_index < len(ordered_steps):
        group_z = groups[group_index][0] if group_index < len(groups) else None
        step_z = ordered_steps[station_index] if station_index < len(ordered_steps) else None
        take_step = step_z is not None and (group_z is None or step_z < group_z - 0.01)
        if take_step:
            pair = step_radii(step_z, [])
            if pair is not None and step_z not in used_steps:
                merged.append((pair[0], pair[1]))
                merged.append((pair[0], pair[2]))
                used_steps.add(step_z)
            station_index += 1
            continue
        z, radii = groups[group_index]
        pair = step_radii(z, radii)
        if pair is not None:
            step_z, r_before, r_after = pair
            if step_z in used_steps:
                if abs(z - step_z) > Z_MERGE_MM:
                    merged.append((z, max(radii)))
                group_index += 1
                continue
            if z < step_z - Z_MERGE_MM:
                merged.append((z, max(radii)))
            merged.append((step_z, r_before))
            merged.append((step_z, r_after))
            for item_z in ordered_steps:
                if abs(item_z - z) <= 0.01 or abs(item_z - step_z) <= 0.01:
                    used_steps.add(item_z)
        else:
            radius = max(radii)
            guided = guide_at.get(z)
            if guided is not None and guided > radius:
                radius = guided
            merged.append((z, radius))
        group_index += 1
        while station_index < len(ordered_steps) and ordered_steps[station_index] <= z + 0.01:
            station_index += 1
    merged = _merge_nearby_steps(merged)
    if guide_pack is not None:
        merged = _raise_profile_to_guide(merged, guide_pack)
    return merged


def _raise_profile_to_guide(profile, guide_pack):
    # 内側辺だけのステーションは、全辺の上側包絡まで戻す。垂直段差の小径側は残す。
    if not profile:
        return profile
    zs = np.array([point[0] for point in profile], dtype=float)
    guided = _envelope_many(guide_pack, zs, 0)
    raised = []
    for index, ((z, radius), guide_radius) in enumerate(zip(profile, guided)):
        if np.isnan(guide_radius) or float(guide_radius) <= radius + 1.0e-9:
            raised.append((z, radius))
            continue
        same_prev = (
            index > 0
            and abs(profile[index - 1][0] - z) <= 1.0e-6
            and profile[index - 1][1] > radius + STEP_DR_MM
        )
        same_next = (
            index + 1 < len(profile)
            and abs(profile[index + 1][0] - z) <= 1.0e-6
            and profile[index + 1][1] > radius + STEP_DR_MM
        )
        if same_prev or same_next:
            raised.append((z, radius))
        else:
            raised.append((z, float(guide_radius)))
    return raised


def _collapse_repaired_profile(profile):
    # はみ出し修復で同じ Z に増えた点は、垂直段差の 2 点だけ残して最大半径へ戻す。
    # 段差の向きは、直前に残した半径へつなぐ。前後グループの最大径では決めない。
    groups = _group_profile(profile, 1.0e-6)
    collapsed = []
    for index, (z, radii) in enumerate(groups):
        if max(radii) - min(radii) <= STEP_DR_MM:
            collapsed.append((z, max(radii)))
            continue
        incoming = collapsed[-1][1] if collapsed else radii[0]
        r_max = max(radii)
        r_small = min(radii)
        next_radii = groups[index + 1][1] if index + 1 < len(groups) else [radii[-1]]
        next_is_large = (
            max(next_radii) - min(next_radii) <= STEP_DR_MM
            and abs(max(next_radii) - r_max) <= STEP_DR_MM
        )
        # 入りも次も大径側なら、同じ Z に残った内側半径は段差ではない。
        if abs(incoming - r_max) <= STEP_DR_MM and next_is_large:
            collapsed.append((z, r_max))
            continue
        if abs(incoming - r_max) <= abs(incoming - r_small):
            collapsed.append((z, r_max))
            collapsed.append((z, r_small))
        else:
            collapsed.append((z, r_small))
            collapsed.append((z, r_max))
    return collapsed


def _merge_nearby_steps(profile, span_mm=0.05):
    # 同じ段差がメッシュ分割で 0.02 mm 以内に二重化したときは、1 つの垂直段差にまとめる。
    if len(profile) < 3:
        return profile
    merged = []
    index = 0
    while index < len(profile):
        z, radius = profile[index]
        if (
            index + 1 < len(profile)
            and abs(profile[index + 1][0] - z) <= Z_MERGE_MM
            and abs(profile[index + 1][1] - radius) > STEP_DR_MM
        ):
            r_before = radius
            r_after = profile[index + 1][1]
            end = index + 1
            while end + 1 < len(profile) and profile[end + 1][0] <= z + span_mm:
                end += 1
                later = profile[end][1]
                # 段差の直後に内側半径が戻っても、段差の到達半径は戻さない。
                if r_before >= r_after and later < r_after - STEP_DR_MM:
                    r_after = later
                elif r_after > r_before and later > r_after + STEP_DR_MM:
                    r_after = later
            merged.append((z, r_before))
            merged.append((z, r_after))
            index = end + 1
            continue
        merged.append((z, radius))
        index += 1
    cleaned = []
    for z, radius in merged:
        if cleaned and abs(z - cleaned[-1][0]) <= Z_MERGE_MM and abs(radius - cleaned[-1][1]) <= 1.0e-6:
            continue
        cleaned.append((z, radius))
    return cleaned


def _upper_profile(profile):
    zs = []
    rs = []
    for z, radius in profile:
        if zs and abs(z - zs[-1]) <= 1.0e-12:
            if radius > rs[-1]:
                rs[-1] = radius
            continue
        zs.append(z)
        rs.append(radius)
    return np.asarray(zs, dtype=float), np.asarray(rs, dtype=float)


def _profile_radius(profile, z):
    zs, rs = _upper_profile(profile)
    if z <= zs[0]:
        return float(rs[0])
    if z >= zs[-1]:
        return float(rs[-1])
    index = int(np.searchsorted(zs, z, side="right") - 1)
    z0, z1 = zs[index], zs[index + 1]
    r0, r1 = rs[index], rs[index + 1]
    if z1 - z0 <= Z_MERGE_MM:
        return float(max(r0, r1))
    t = (z - z0) / (z1 - z0)
    return float(r0 + t * (r1 - r0))


def _refine(profile, pack):
    # 弦が実形状より内側、または外側へ公差を超えて離れる区間を割る。
    for _ in range(8):
        probes = []
        spans = []
        for index in range(len(profile) - 1):
            z0, r0 = profile[index]
            z1, r1 = profile[index + 1]
            if z1 - z0 <= REFINE_MIN_MM:
                continue
            for fraction in (0.25, 0.5, 0.75):
                z = z0 + fraction * (z1 - z0)
                chord = r0 + fraction * (r1 - r0)
                probes.append(z)
                spans.append((index, z, chord))
        if not probes:
            break
        envelope = _envelope_many(pack, probes, 0)
        worst = {}
        for (index, z, chord), radius in zip(spans, envelope):
            if np.isnan(radius):
                continue
            under = float(radius) - chord
            over = chord - float(radius)
            if under > CHORD_TOL_MM:
                gap = under
            elif over > OUTWARD_TOL_MM:
                gap = over
            else:
                continue
            previous = worst.get(index)
            if previous is None or gap > previous[0]:
                worst[index] = (gap, z, float(radius))
        added = []
        for gap, z, radius in worst.values():
            if gap > CHORD_TOL_MM:
                added.append((z, radius))
        if not added:
            break
        profile = _sort_profile(profile + added)
    return profile


def vertex_overhang(vertices, origin, axis, profile):
    delta = vertices - origin
    z = delta @ axis
    radial = delta - z[:, None] * axis
    radius = np.linalg.norm(radial, axis=1)
    zs, rs = _upper_profile(profile)
    index = np.searchsorted(zs, z, side="right") - 1
    index = np.clip(index, 0, len(zs) - 2)
    z0 = zs[index]
    z1 = zs[index + 1]
    r0 = rs[index]
    r1 = rs[index + 1]
    span = z1 - z0
    t = np.clip((z - z0) / np.maximum(span, 1.0e-15), 0.0, 1.0)
    envelope = np.where(span <= 1.0e-12, np.maximum(r0, r1), r0 + t * (r1 - r0))
    envelope = np.where(z <= zs[0], rs[0], envelope)
    envelope = np.where(z >= zs[-1], rs[-1], envelope)
    gap = radius - envelope
    return float(np.max(gap)) if len(gap) else 0.0


def _check_points(vertices, edges):
    if len(edges) == 0:
        return vertices
    p0, p1 = _edge_ends(edges)
    return np.vstack((vertices, 0.5 * (p0 + p1)))


def _repair_overhang(profile, pack, points, origin, axis, guide_pack=None):
    for _ in range(5):
        delta = points - origin
        z = delta @ axis
        radial = delta - z[:, None] * axis
        radius = np.linalg.norm(radial, axis=1)
        zs, rs = _upper_profile(profile)
        index = np.clip(np.searchsorted(zs, z, side="right") - 1, 0, len(zs) - 2)
        z0 = zs[index]
        z1 = zs[index + 1]
        r0 = rs[index]
        r1 = rs[index + 1]
        span = np.maximum(z1 - z0, 1.0e-12)
        t = np.clip((z - z0) / span, 0.0, 1.0)
        envelope = r0 + t * (r1 - r0)
        gap = radius - envelope
        bad = np.flatnonzero(gap > OVERHANG_FIX_MM)
        if bad.size == 0:
            break
        extra_z = z[bad]
        extra_r = _envelope_many(pack, extra_z, 0)
        buckets = {}
        for sample_z, sample_r, point_r in zip(extra_z, extra_r, radius[bad]):
            radius_here = float(point_r) if np.isnan(sample_r) else max(float(sample_r), float(point_r))
            key = int(round(float(sample_z) / Z_MERGE_MM))
            previous = buckets.get(key)
            if previous is None or radius_here > previous[1]:
                buckets[key] = (float(sample_z), radius_here)
        profile = _sort_profile(profile + list(buckets.values()))
    return profile


def analyze_step(path, keep_shape=False, keep_edges=False):
    started = time.perf_counter()
    shape = read_step(path)
    counts = topology_counts(shape)
    if counts["faces"] <= 0:
        raise RuntimeError("面がありません")
    vertices, edges, mesh_stats = mesh_shape(shape)
    axis_fit = estimate_axis(shape, vertices)
    profile_edges = prune_inner_edges(edges, vertices, axis_fit["origin"], axis_fit["axis"])
    profile, pack = build_profile(profile_edges, axis_fit["origin"], axis_fit["axis"])
    guide_pack = pack if len(profile_edges) == len(edges) else _pack_edges(edges, axis_fit["origin"], axis_fit["axis"])
    check_points = _check_points(vertices, edges)
    profile = _restore_vertical_steps(profile, pack, guide_pack)
    profile = _repair_overhang(profile, pack, check_points, axis_fit["origin"], axis_fit["axis"], guide_pack)
    profile = _collapse_repaired_profile(profile)
    overhang = vertex_overhang(check_points, axis_fit["origin"], axis_fit["axis"], profile)
    if overhang > OVERHANG_FIX_MM and len(profile_edges) < len(edges):
        profile, pack = build_profile(edges, axis_fit["origin"], axis_fit["axis"])
        profile = _restore_vertical_steps(profile, pack, pack)
        profile = _repair_overhang(profile, pack, check_points, axis_fit["origin"], axis_fit["axis"], pack)
        profile = _collapse_repaired_profile(profile)
        overhang = vertex_overhang(check_points, axis_fit["origin"], axis_fit["axis"], profile)
        profile_edges = edges
    mesh_stats["kept_edges"] = len(profile_edges)
    mesh_stats["all_edges"] = len(edges)
    zs = [point[0] for point in profile]
    radii = [point[1] for point in profile]
    z_length = max(zs) - min(zs)
    max_diameter = 2.0 * max(radii)
    warnings = []
    if axis_fit["warning"]:
        warnings.append(axis_fit["warning"])
    if counts["solids"] == 0 and counts["shells_or_surfaces"] > 0:
        warnings.append("ソリッドが無くシェルまたはサーフェスだけです")
    if mesh_stats["fallback_faces"] > 0:
        warnings.append("メッシュ欠損を UV 格子で補完しました: {} 面".format(mesh_stats["fallback_faces"]))
    if z_length < 10.0 or z_length > 2000.0:
        warnings.append("全長が想定範囲外です: {:.3f} mm".format(z_length))
    if max_diameter < 2.0 or max_diameter > 500.0:
        warnings.append("最大径が想定範囲外です: {:.3f} mm".format(max_diameter))
    if overhang > 0.01:
        warnings.append("はみ出しが残っています: {:.4f} mm".format(overhang))
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    warning = " / ".join(warnings)
    result = {
        "counts": counts,
        "axis": axis_fit,
        "profile": profile,
        "vertices": vertices,
        "origin": axis_fit["origin"],
        "direction": axis_fit["axis"],
        "z_length": z_length,
        "max_diameter": max_diameter,
        "overhang": overhang,
        "elapsed_ms": elapsed_ms,
        "warning": warning,
        "fallback_faces": mesh_stats["fallback_faces"],
        "mesh": mesh_stats,
        "status": "warning" if warning else "ok",
    }
    if keep_shape:
        result["shape"] = shape
    if keep_edges:
        result["edges"] = edges
        result["check_points"] = check_points
    return result


def vertex_zr(vertices, origin, axis):
    delta = vertices - origin
    z = delta @ axis
    radial = delta - z[:, None] * axis
    radius = np.linalg.norm(radial, axis=1)
    return list(zip(z.tolist(), radius.tolist()))
