"""
Object-graph layer on top of nrbf.py primitives.
Parses an entire BinaryFormatter stream into a tree of Node objects that can
be edited and re-serialized back to identical bytes (when unedited).
"""
from nrbf import (
    Reader, Writer, PRIMITIVE_READERS, PRIMITIVE_WRITERS,
    RT_SerializedStreamHeader, RT_ClassWithId, RT_SystemClassWithMembers,
    RT_ClassWithMembers, RT_SystemClassWithMembersAndTypes,
    RT_ClassWithMembersAndTypes, RT_BinaryObjectString, RT_BinaryArray,
    RT_MemberPrimitiveTyped, RT_MemberReference, RT_ObjectNull, RT_MessageEnd,
    RT_BinaryLibrary, RT_ObjectNullMultiple256, RT_ObjectNullMultiple,
    RT_ArraySinglePrimitive, RT_ArraySingleObject, RT_ArraySingleString,
    BT_Primitive, BT_String, BT_Object, BT_SystemClass, BT_Class,
    BT_ObjectArray, BT_StringArray, BT_PrimitiveArray,
)


class Node:
    kind = None  # 'class' | 'array' | 'string' | 'primitive' | 'ref' | 'null'


class ClassNode(Node):
    kind = 'class'
    def __init__(self, obj_id, class_name, library_id, library_name, member_names, member_types, is_system):
        self.obj_id = obj_id
        self.class_name = class_name
        self.library_id = library_id
        self.library_name = library_name
        self.member_names = member_names      # list[str]
        self.member_types = member_types       # list[(binary_type, extra)]
        self.is_system = is_system
        self.values = []                       # list[Node or python primitive]
        self.full_definition = True            # True if this occurrence wrote full ClassInfo
        self.metadata_ref = None               # if not full_definition, obj_id of the defining occurrence

    def get(self, name, default=None):
        if name in self.member_names:
            return self.values[self.member_names.index(name)]
        return default

    def set(self, name, value):
        if name in self.member_names:
            self.values[self.member_names.index(name)] = value
        else:
            raise KeyError(name)

    def to_py(self, seen=None):
        seen = seen or set()
        d = {"__class__": self.class_name}
        for n, v in zip(self.member_names, self.values):
            d[n] = _to_py(v, seen)
        return d


class ArrayNode(Node):
    kind = 'array'
    def __init__(self, obj_id, array_kind, item_prim_type=None):
        self.obj_id = obj_id
        self.array_kind = array_kind  # 'object' | 'string' | 'primitive'
        self.item_prim_type = item_prim_type
        self.items = []

    def to_py(self, seen=None):
        seen = seen or set()
        return [_to_py(it, seen) for it in self.items]


class BinaryArrayNode(Node):
    kind = 'binarray'
    def __init__(self, obj_id, array_type, rank, lengths, lower_bounds, type_enum, extra):
        self.obj_id = obj_id
        self.array_type = array_type
        self.rank = rank
        self.lengths = lengths
        self.lower_bounds = lower_bounds
        self.type_enum = type_enum
        self.extra = extra
        self.items = []

    def to_py(self, seen=None):
        seen = seen or set()
        return [_to_py(it, seen) for it in self.items]


class StringNode(Node):
    kind = 'string'
    def __init__(self, obj_id, value):
        self.obj_id = obj_id
        self.value = value


class RefNode(Node):
    kind = 'ref'
    def __init__(self, ref_id):
        self.ref_id = ref_id


class NullNode(Node):
    kind = 'null'


def _to_py(v, seen):
    if isinstance(v, ClassNode):
        if v.obj_id in seen:
            return f"<ref {v.obj_id}>"
        seen = seen | {v.obj_id}
        return v.to_py(seen)
    if isinstance(v, ArrayNode):
        return v.to_py(seen)
    if isinstance(v, BinaryArrayNode):
        return v.to_py(seen)
    if isinstance(v, StringNode):
        return v.value
    if isinstance(v, RefNode):
        return f"<ref {v.ref_id}>"
    if isinstance(v, NullNode):
        return None
    return v  # plain python primitive


class Parser:
    def __init__(self, data: bytes):
        self.r = Reader(data)
        self.libraries = {}          # library_id -> name
        self.classes_by_id = {}      # obj_id (metadata id) -> ClassNode (template, first occurrence)
        self.objects_by_id = {}      # obj_id -> Node (for MemberReference resolution)
        self.header = None
        self.records = []            # top-level records in order

    def parse(self):
        while True:
            rt = self.r.u8()
            if rt == RT_SerializedStreamHeader:
                root_id = self.r.i32(); header_id = self.r.i32()
                major = self.r.i32(); minor = self.r.i32()
                self.header = (root_id, header_id, major, minor)
                continue
            if rt == RT_BinaryLibrary:
                lib_id = self.r.i32()
                lib_name = self.r.length_prefixed_string()
                self.libraries[lib_id] = lib_name
                continue
            if rt == RT_MessageEnd:
                break
            node = self._read_record(rt)
            self.records.append(node)
        return self

    # ---- record dispatch (rt already consumed) ----
    def _read_record(self, rt):
        if rt in (RT_ClassWithMembersAndTypes, RT_SystemClassWithMembersAndTypes):
            return self._read_class_full(rt)
        if rt == RT_ClassWithId:
            return self._read_class_with_id()
        if rt == RT_BinaryObjectString:
            return self._read_string()
        if rt == RT_MemberReference:
            ref_id = self.r.i32()
            return RefNode(ref_id)
        if rt == RT_ObjectNull:
            return NullNode()
        if rt == RT_ArraySingleObject:
            return self._read_array_single(rt)
        if rt == RT_ArraySingleString:
            return self._read_array_single(rt)
        if rt == RT_ArraySinglePrimitive:
            return self._read_array_single(rt)
        if rt == RT_MemberPrimitiveTyped:
            ptype = self.r.u8()
            val = PRIMITIVE_READERS[ptype](self.r)
            return ('__prim__', ptype, val)
        if rt == RT_BinaryArray:
            return self._read_binary_array()
        if rt == RT_ObjectNullMultiple256:
            count = self.r.u8()
            return ('__nulls__', count)
        if rt == RT_ObjectNullMultiple:
            count = self.r.i32()
            return ('__nulls__', count)
        raise NotImplementedError(f"Unsupported record type {rt} at offset {self.r.pos}")

    def _read_array_items(self, total):
        items = []
        while len(items) < total:
            rt2 = self.r.u8()
            val = self._read_record(rt2)
            if isinstance(val, tuple) and val[0] == '__prim__':
                items.append(val[2])
            elif isinstance(val, tuple) and val[0] == '__nulls__':
                items.extend(NullNode() for _ in range(val[1]))
            else:
                items.append(val)
        return items

    def _read_member_type_info(self, count):
        btypes = [self.r.u8() for _ in range(count)]
        extras = []
        for bt in btypes:
            if bt == BT_Primitive:
                extras.append(self.r.u8())
            elif bt == BT_String:
                extras.append(None)
            elif bt == BT_Object:
                extras.append(None)
            elif bt == BT_SystemClass:
                extras.append(self.r.length_prefixed_string())
            elif bt == BT_Class:
                name = self.r.length_prefixed_string()
                lib_id = self.r.i32()
                extras.append((name, lib_id))
            elif bt == BT_ObjectArray:
                extras.append(None)
            elif bt == BT_StringArray:
                extras.append(None)
            elif bt == BT_PrimitiveArray:
                extras.append(self.r.u8())
            else:
                raise NotImplementedError(f"binary type {bt}")
        return list(zip(btypes, extras))

    def _read_class_full(self, rt):
        is_system = (rt == RT_SystemClassWithMembersAndTypes)
        obj_id = self.r.i32()
        class_name = self.r.length_prefixed_string()
        member_count = self.r.i32()
        member_names = [self.r.length_prefixed_string() for _ in range(member_count)]
        member_types = self._read_member_type_info(member_count)
        if is_system:
            library_id = None
            library_name = "mscorlib"
        else:
            library_id = self.r.i32()
            library_name = self.libraries.get(library_id, "?")
        node = ClassNode(obj_id, class_name, library_id, library_name, member_names, member_types, is_system)
        node.full_definition = True
        self.objects_by_id[obj_id] = node
        self.classes_by_id[obj_id] = node
        self._fill_class_values(node)
        return node

    def _read_class_with_id(self):
        obj_id = self.r.i32()
        metadata_id = self.r.i32()
        template = self.classes_by_id[metadata_id]
        node = ClassNode(obj_id, template.class_name, template.library_id, template.library_name,
                          template.member_names, template.member_types, template.is_system)
        node.full_definition = False
        node.metadata_ref = metadata_id
        self.objects_by_id[obj_id] = node
        self._fill_class_values(node)
        return node

    def _fill_class_values(self, node):
        for (bt, extra) in node.member_types:
            if bt == BT_Primitive:
                val = PRIMITIVE_READERS[extra](self.r)
                node.values.append(val)
            else:
                rt = self.r.u8()
                val = self._read_record(rt)
                if isinstance(val, tuple) and val[0] == '__prim__':
                    val = val[2]
                node.values.append(val)

    def _read_string(self):
        obj_id = self.r.i32()
        s = self.r.length_prefixed_string()
        node = StringNode(obj_id, s)
        self.objects_by_id[obj_id] = node
        return node

    def _read_array_single(self, rt):
        obj_id = self.r.i32()
        length = self.r.i32()
        if rt == RT_ArraySinglePrimitive:
            ptype = self.r.u8()
            node = ArrayNode(obj_id, 'primitive', ptype)
            reader = PRIMITIVE_READERS[ptype]
            for _ in range(length):
                node.items.append(reader(self.r))
        else:
            kind = 'object' if rt == RT_ArraySingleObject else 'string'
            node = ArrayNode(obj_id, kind)
            node.items = self._read_array_items(length)
        self.objects_by_id[obj_id] = node
        return node

    def _read_binary_array(self):
        obj_id = self.r.i32()
        array_type = self.r.u8()  # 0 Single,1 Jagged,2 Rectangular,3 SingleOffset,4 JaggedOffset,5 RectangularOffset
        rank = self.r.i32()
        lengths = [self.r.i32() for _ in range(rank)]
        lower_bounds = None
        if array_type in (3, 4, 5):
            lower_bounds = [self.r.i32() for _ in range(rank)]
        bt = self.r.u8()
        extra = None
        if bt == BT_Primitive:
            extra = self.r.u8()
        elif bt == BT_SystemClass:
            extra = self.r.length_prefixed_string()
        elif bt == BT_Class:
            name = self.r.length_prefixed_string()
            lib_id = self.r.i32()
            extra = (name, lib_id)
        elif bt == BT_PrimitiveArray:
            extra = self.r.u8()
        total = 1
        for L in lengths:
            total *= L
        node = BinaryArrayNode(obj_id, array_type, rank, lengths, lower_bounds, bt, extra)
        if bt == BT_Primitive:
            reader = PRIMITIVE_READERS[extra]
            for _ in range(total):
                node.items.append(reader(self.r))
        else:
            node.items = self._read_array_items(total)
        self.objects_by_id[obj_id] = node
        return node


class Serializer:
    def __init__(self, parser):
        self.p = parser
        self.w = Writer()

    def write(self):
        root_id, header_id, major, minor = self.p.header
        self.w.u8(RT_SerializedStreamHeader)
        self.w.i32(root_id); self.w.i32(header_id); self.w.i32(major); self.w.i32(minor)
        self.emitted_libs = set()
        for node in self.p.records:
            self._write_record(node)
        self.w.u8(RT_MessageEnd)
        return self.w.getvalue()

    def _ensure_library(self, node: ClassNode):
        if node.is_system:
            return
        if node.library_id not in self.emitted_libs:
            self.w.u8(RT_BinaryLibrary)
            self.w.i32(node.library_id)
            self.w.length_prefixed_string(node.library_name)
            self.emitted_libs.add(node.library_id)

    def _write_record(self, node):
        if isinstance(node, ClassNode):
            self._write_class(node)
        elif isinstance(node, ArrayNode):
            self._write_array(node)
        elif isinstance(node, BinaryArrayNode):
            self._write_binary_array(node)
        elif isinstance(node, StringNode):
            self.w.u8(RT_BinaryObjectString)
            self.w.i32(node.obj_id)
            self.w.length_prefixed_string(node.value)
        elif isinstance(node, RefNode):
            self.w.u8(RT_MemberReference)
            self.w.i32(node.ref_id)
        elif isinstance(node, NullNode):
            self.w.u8(RT_ObjectNull)
        else:
            raise TypeError(f"unexpected node {node!r}")

    def _write_member_type_info(self, member_types):
        for bt, extra in member_types:
            self.w.u8(bt)
        for bt, extra in member_types:
            if bt == BT_Primitive:
                self.w.u8(extra)
            elif bt in (BT_String, BT_Object, BT_ObjectArray, BT_StringArray):
                pass
            elif bt == BT_SystemClass:
                self.w.length_prefixed_string(extra)
            elif bt == BT_Class:
                name, lib_id = extra
                self.w.length_prefixed_string(name)
                self.w.i32(lib_id)
            elif bt == BT_PrimitiveArray:
                self.w.u8(extra)

    def _write_class(self, node: ClassNode):
        if node.full_definition:
            self._ensure_library(node)
            for bt, extra in node.member_types:
                if bt == BT_Class:
                    name, lib_id = extra
                    if lib_id not in self.emitted_libs:
                        self.w.u8(RT_BinaryLibrary)
                        self.w.i32(lib_id)
                        self.w.length_prefixed_string(self.p.libraries.get(lib_id, "?"))
                        self.emitted_libs.add(lib_id)
            rt = 4 if node.is_system else 5
            self.w.u8(rt)
            self.w.i32(node.obj_id)
            self.w.length_prefixed_string(node.class_name)
            self.w.i32(len(node.member_names))
            for n in node.member_names:
                self.w.length_prefixed_string(n)
            self._write_member_type_info(node.member_types)
            if not node.is_system:
                self.w.i32(node.library_id)
        else:
            self.w.u8(RT_ClassWithId)
            self.w.i32(node.obj_id)
            self.w.i32(node.metadata_ref)
        self._write_class_values(node)

    def _write_class_values(self, node: ClassNode):
        for (bt, extra), val in zip(node.member_types, node.values):
            if bt == BT_Primitive:
                PRIMITIVE_WRITERS[extra](self.w, val)
            else:
                self._write_record(val)

    def _write_array(self, node: ArrayNode):
        if node.array_kind == 'primitive':
            self.w.u8(RT_ArraySinglePrimitive)
            self.w.i32(node.obj_id)
            self.w.i32(len(node.items))
            self.w.u8(node.item_prim_type)
            writer = PRIMITIVE_WRITERS[node.item_prim_type]
            for it in node.items:
                writer(self.w, it)
        else:
            rt = RT_ArraySingleObject if node.array_kind == 'object' else RT_ArraySingleString
            self.w.u8(rt)
            self.w.i32(node.obj_id)
            self.w.i32(len(node.items))
            self._write_items_with_null_runs(node.items)


    def _write_binary_array(self, node: BinaryArrayNode):
        self.w.u8(RT_BinaryArray)
        self.w.i32(node.obj_id)
        self.w.u8(node.array_type)
        self.w.i32(node.rank)
        for L in node.lengths:
            self.w.i32(L)
        if node.lower_bounds is not None:
            for lb in node.lower_bounds:
                self.w.i32(lb)
        self.w.u8(node.type_enum)
        if node.type_enum == BT_Primitive:
            self.w.u8(node.extra)
        elif node.type_enum == BT_SystemClass:
            self.w.length_prefixed_string(node.extra)
        elif node.type_enum == BT_Class:
            name, lib_id = node.extra
            self.w.length_prefixed_string(name)
            self.w.i32(lib_id)
        elif node.type_enum == BT_PrimitiveArray:
            self.w.u8(node.extra)
        if node.type_enum == BT_Primitive:
            writer = PRIMITIVE_WRITERS[node.extra]
            for it in node.items:
                writer(self.w, it)
        else:
            self._write_items_with_null_runs(node.items)

    def _write_items_with_null_runs(self, items):
        i = 0
        n = len(items)
        while i < n:
            if isinstance(items[i], NullNode):
                j = i
                while j < n and isinstance(items[j], NullNode):
                    j += 1
                count = j - i
                if count == 1:
                    self.w.u8(RT_ObjectNull)
                elif count <= 255:
                    self.w.u8(RT_ObjectNullMultiple256)
                    self.w.u8(count)
                else:
                    self.w.u8(RT_ObjectNullMultiple)
                    self.w.i32(count)
                i = j
            else:
                self._write_record(items[i])
                i += 1


def load(data: bytes) -> Parser:
    return Parser(data).parse()


def dump(parser: Parser) -> bytes:
    return Serializer(parser).write()
