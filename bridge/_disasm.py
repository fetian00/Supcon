# -*- coding: utf-8 -*-
"""用 capstone 反汇编 CreateSDFFFactory / CreateObjectFactory，
精确定位崩溃原因与调用签名。
"""
import struct
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

try:
    from capstone import Cs, CS_ARCH_X86, CS_MODE_32
except ImportError:
    print("需要 capstone: pip install capstone")
    sys.exit(1)

DLL = Path(r"C:\Users\Lenovo\Desktop\SDFF2XML工具\SDFFD.dll")
data = DLL.read_bytes()

pe = struct.unpack_from("<I", data, 0x3C)[0]
nsec = struct.unpack_from("<H", data, pe + 6)[0]
optsz = struct.unpack_from("<H", data, pe + 20)[0]
opt = pe + 24
magic = struct.unpack_from("<H", data, opt)[0]
ddoff = opt + (112 if magic == 0x20B else 96)
exp_rva = struct.unpack_from("<I", data, ddoff)[0]
sec_off = opt + optsz
secs = []
for i in range(nsec):
    o = sec_off + i * 40
    nm = data[o:o + 8].rstrip(b"\0").decode("ascii", "replace")
    vsz, va, rsz, rp = struct.unpack_from("<IIII", data, o + 8)
    secs.append((nm, va, vsz, rp, rsz))


def rva2off(rva):
    for nm, va, vsz, rp, rsz in secs:
        if va <= rva < va + max(vsz, rsz):
            return rp + (rva - va)
    return None


eo = rva2off(exp_rva)
(_, _, _, _, name_rva, base, nfunc, nname,
 funcs_rva, names_rva, ords_rva) = struct.unpack_from("<IIHHIIIIIII", data, eo)
fo, no, oo = rva2off(funcs_rva), rva2off(names_rva), rva2off(ords_rva)

exports = {}
for i in range(nname):
    nr = struct.unpack_from("<I", data, no + i * 4)[0]
    oi = struct.unpack_from("<H", data, oo + i * 2)[0]
    fr = struct.unpack_from("<I", data, fo + oi * 4)[0]
    n_off = rva2off(nr)
    nm = data[n_off:data.index(b"\0", n_off)].decode("ascii", "replace")
    exports[nm] = fr

# 建立 RVA→VA 映射（代码里直接引用的地址是 VA）
md = Cs(CS_ARCH_X86, CS_MODE_32)
md.detail = False

for target in ("CreateSDFFFactory", "CreateObjectFactory"):
    rva = exports[target]
    off = rva2off(rva)
    print("=" * 80)
    print(f"{target}  RVA=0x{rva:08X}")
    print("=" * 80)
    code = data[off:off + 140]
    for ins in md.disasm(code, rva):
        print(f"  0x{ins.address:08X}  {ins.mnemonic:<8} {ins.op_str}")
        if ins.mnemonic in ("ret", "retf") or ins.address > rva + 130:
            break
    print()
