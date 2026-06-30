"""
Minimal .NET Remoting Binary Format (NRBF / BinaryFormatter) reader & writer.
Implements enough of MS-NRBF to round-trip Unity C# save files made with
System.Runtime.Serialization.Formatters.Binary.BinaryFormatter.

Object model exposed to callers:
  - dicts for class instances: {"__class__": classname, "__library__": libname, "fields": {...}}
  - python list for arrays/lists
  - python primitives for primitive members
  - ObjRef(id) placeholder resolved into a graph with `resolve_refs`

This is intentionally a faithful low-level mirror of the byte stream so that
re-serialization is byte-identical when no edits are made.
"""
import struct
import io

# Record type enum (MS-NRBF 2.1.2.1)
RT_SerializedStreamHeader = 0
RT_ClassWithId = 1
RT_SystemClassWithMembers = 2
RT_ClassWithMembers = 3
RT_SystemClassWithMembersAndTypes = 4
RT_ClassWithMembersAndTypes = 5
RT_BinaryObjectString = 6
RT_BinaryArray = 7
RT_MemberPrimitiveTyped = 8
RT_MemberReference = 9
RT_ObjectNull = 10
RT_MessageEnd = 11
RT_BinaryLibrary = 12
RT_ObjectNullMultiple256 = 13
RT_ObjectNullMultiple = 14
RT_ArraySinglePrimitive = 15
RT_ArraySingleObject = 16
RT_ArraySingleString = 17
RT_MethodCall = 21
RT_MethodReturn = 22

# Primitive type enum (MS-NRBF 2.1.2.3)
PT_Boolean=1; PT_Byte=2; PT_Char=3; PT_Decimal=5; PT_Double=6; PT_Int16=7
PT_Int32=8; PT_Int64=9; PT_SByte=10; PT_Single=11; PT_TimeSpan=12; PT_DateTime=13
PT_UInt16=14; PT_UInt32=15; PT_UInt64=16; PT_Null=17; PT_String=18

# BinaryType enum (MS-NRBF 2.1.2.2)
BT_Primitive=0; BT_String=1; BT_Object=2; BT_SystemClass=3; BT_Class=4; BT_ObjectArray=5; BT_StringArray=6; BT_PrimitiveArray=7


class Reader:
    def __init__(self, data: bytes):
        self.buf = data
        self.pos = 0

    def read(self, n):
        b = self.buf[self.pos:self.pos+n]
        if len(b) != n:
            raise EOFError(f"wanted {n} bytes at {self.pos}, got {len(b)}")
        self.pos += n
        return b

    def u8(self):
        return self.read(1)[0]

    def i32(self):
        return struct.unpack('<i', self.read(4))[0]

    def u32(self):
        return struct.unpack('<I', self.read(4))[0]

    def i64(self):
        return struct.unpack('<q', self.read(8))[0]

    def f32(self):
        return struct.unpack('<f', self.read(4))[0]

    def f64(self):
        return struct.unpack('<d', self.read(8))[0]

    def i16(self):
        return struct.unpack('<h', self.read(2))[0]

    def u16(self):
        return struct.unpack('<H', self.read(2))[0]

    def length_prefixed_string(self):
        # 7-bit encoded length (LEB128-ish, MS-NRBF 2.1.1.1)
        length = 0
        shift = 0
        while True:
            b = self.u8()
            length |= (b & 0x7f) << shift
            if not (b & 0x80):
                break
            shift += 7
        raw = self.read(length)
        return raw.decode('utf-8')

    def eof(self):
        return self.pos >= len(self.buf)


class Writer:
    def __init__(self):
        self.buf = bytearray()

    def write(self, b):
        self.buf += b

    def u8(self, v):
        self.buf.append(v & 0xff)

    def i32(self, v):
        self.buf += struct.pack('<i', v)

    def u32(self, v):
        self.buf += struct.pack('<I', v)

    def i64(self, v):
        self.buf += struct.pack('<q', v)

    def f32(self, v):
        self.buf += struct.pack('<f', v)

    def f64(self, v):
        self.buf += struct.pack('<d', v)

    def i16(self, v):
        self.buf += struct.pack('<h', v)

    def u16(self, v):
        self.buf += struct.pack('<H', v)

    def length_prefixed_string(self, s: str):
        raw = s.encode('utf-8')
        length = len(raw)
        while True:
            b = length & 0x7f
            length >>= 7
            if length:
                self.u8(b | 0x80)
            else:
                self.u8(b)
                break
        self.write(raw)

    def getvalue(self):
        return bytes(self.buf)


PRIMITIVE_READERS = {
    PT_Boolean: lambda r: bool(r.u8()),
    PT_Byte: lambda r: r.u8(),
    PT_Char: lambda r: _read_char(r),
    PT_Double: lambda r: r.f64(),
    PT_Int16: lambda r: r.i16(),
    PT_Int32: lambda r: r.i32(),
    PT_Int64: lambda r: r.i64(),
    PT_SByte: lambda r: struct.unpack('<b', r.read(1))[0],
    PT_Single: lambda r: r.f32(),
    PT_UInt16: lambda r: r.u16(),
    PT_UInt32: lambda r: r.u32(),
    PT_UInt64: lambda r: struct.unpack('<Q', r.read(8))[0],
    PT_String: lambda r: r.length_prefixed_string(),
    PT_TimeSpan: lambda r: r.i64(),
    PT_DateTime: lambda r: r.read(8),
    PT_Decimal: lambda r: r.length_prefixed_string(),
}

PRIMITIVE_WRITERS = {
    PT_Boolean: lambda w, v: w.u8(1 if v else 0),
    PT_Byte: lambda w, v: w.u8(v),
    PT_Char: lambda w, v: _write_char(w, v),
    PT_Double: lambda w, v: w.f64(v),
    PT_Int16: lambda w, v: w.i16(v),
    PT_Int32: lambda w, v: w.i32(v),
    PT_Int64: lambda w, v: w.i64(v),
    PT_SByte: lambda w, v: w.write(struct.pack('<b', v)),
    PT_Single: lambda w, v: w.f32(v),
    PT_UInt16: lambda w, v: w.u16(v),
    PT_UInt32: lambda w, v: w.u32(v),
    PT_UInt64: lambda w, v: w.write(struct.pack('<Q', v)),
    PT_String: lambda w, v: w.length_prefixed_string(v),
    PT_TimeSpan: lambda w, v: w.i64(v),
    PT_DateTime: lambda w, v: w.write(v),
    PT_Decimal: lambda w, v: w.length_prefixed_string(v),
}


def _read_char(r):
    first = r.u8()
    if first < 0x80:
        return chr(first)
    elif first & 0xE0 == 0xC0:
        second = r.u8()
        cp = ((first & 0x1F) << 6) | (second & 0x3F)
        return chr(cp)
    elif first & 0xF0 == 0xE0:
        second = r.u8(); third = r.u8()
        cp = ((first & 0x0F) << 12) | ((second & 0x3F) << 6) | (third & 0x3F)
        return chr(cp)
    else:
        fourth = r.u8(); second = r.u8(); third = r.u8()
        return chr(first)


def _write_char(w, ch):
    cp = ord(ch)
    if cp < 0x80:
        w.u8(cp)
    elif cp < 0x800:
        w.u8(0xC0 | (cp >> 6))
        w.u8(0x80 | (cp & 0x3F))
    else:
        w.u8(0xE0 | (cp >> 12))
        w.u8(0x80 | ((cp >> 6) & 0x3F))
        w.u8(0x80 | (cp & 0x3F))
