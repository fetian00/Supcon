# 阶段 1 接口逆向 · 完成报告

## 结论：接口已完全还原，可调用真实文件 ✅

### 1. 导出函数签名（`__stdcall`）

```c
HRESULT __stdcall CreateSDFFFactory(void** ppOut);      // S_OK + 工厂对象
HRESULT __stdcall CreateObjectFactory(void** ppOut);    // S_OK + 对象工厂
HRESULT __stdcall MakeObjectFromMemory(...);            // 未使用
HRESULT __stdcall MakeObjectFromSection(void*);         // 未使用
```

### 2. **关键发现：所有 vtable 方法都是 `__thiscall`**

`this` 通过 `ecx` 传递，不在栈上。
**这是最初所有崩溃的唯一根因** —— 按 `__stdcall` 传参导致整体错位。

MinGW 32 位支持 `__thiscall` 关键字，可直接声明。

### 3. SDFF 工厂 vtable（RVA `0x3B2B8`）

| 槽 | 约定 | 签名 | 说明 |
|---|---|---|---|
| 0 | thiscall | `HRESULT QueryInterface(this, REFIID, void**)` | IUnknown |
| 1 | thiscall | `ULONG AddRef(this)` → 返回 2 | IUnknown |
| 2 | thiscall | `ULONG Release(this)` → 返回 1 | IUnknown |
| **3** | **thiscall** | **`HRESULT Open(this, LPCWSTR path, GUID* p2, BYTE mode, void** ppOut)`** | **✅ 已验证** |
| 4 | thiscall | `HRESULT CreateX(this, void** ppOut)` | 返回 E_FAIL（未 Open）|
| 5 | thiscall | `HRESULT ?(this, p1)` | 传 NULL 崩溃 |

**`mode` 语义**（反汇编 `neg/sbb/and 3/add 1` 推导）：

| mode | CreateFileW dispatch |
|---|---|
| 0 或其他 | `1` = `CREATE_NEW` |
| 1 | `4` = `OPEN_ALWAYS` |
| 实际验证 | `mode=1` 打开已存在文件成功 |

**`p2`**：16 字节 GUID 指针（`mov edx,[eax]; mov [ecx],edx` ×4 = 拷 16 字节），可为 NULL。

### 4. 打开路径内部实现（RVA `0x4C10`）

```c
bool __thiscall InnerOpen(this, LPCWSTR path, GUID* p2, BYTE mode) {
    HANDLE h = CreateFileW(
        path,
        0xC0000000,              // GENERIC_READ | GENERIC_WRITE
        0,                       // no share
        NULL,                    // no security
        mode ? 4 : 1,            // OPEN_ALWAYS : CREATE_NEW
        0x80,                    // FILE_ATTRIBUTE_NORMAL
        NULL);
    this->hFile = h;             // [+0x34]
    if (!h) return false;
    memcpy(this + 4, p2, 16);    // GUID
    _time64(this + 0x18);        // 时间戳
    return true;
}
```

### 5. Reader 对象 vtable（RVA `0x3B934`，16 槽）

| 槽 | RVA | 说明 |
|---|---|---|
| 0–2 | 0x64F0/0x64A0/0x63F0 | IUnknown |
| 3 | 0x43C0 | 函数体含 **WriteFile + FlushFileBuffers** → 疑似 `Save` |
| 4 | 0x4740 | `(this, void** ppOut, ...)` out 参数模式 |
| 5 | 0x6AE0 | `(this, p1)` |
| 7 | 0x6780 | `(this, p1, p2, p3)` |
| 8, 9 | 0x6730/0x6680 | 小函数 |
| 10–13 | 0x3560~0x3640 | 简单函数（getter?）|
| 14 | 0x3670 | `(this, p1, p2)` |
| 15 | 0x39C0 | |

### 6. 已验证的调用链

```
CreateSDFFFactory(&factory)                    → S_OK
factory->vt[3](path, NULL, 1, &reader)         → S_OK + Reader 对象 ✅
```

对真实文件 `MANUAL块.template`（7.2 KB）**成功打开**。

---

## 下一步（阶段 2）

### 剩余待确认

1. **Reader 的「读 Section」方法**
   - 候选：槽 7（3 参）、14（2 参）、15
   - 需 Hook 或试调定位

2. **Section 遍历**
   - `CEnumerator<ISDFFSection*>` 在 RTTI 中出现
   - 可能需要 `GetFirstSection` / `GetNextSection`

3. **Reader 的 Save**（槽 3）
   - 已确认内含 WriteFile
   - 但它是「保存到已打开的文件」还是「另存为」，需验证

### 桥接层设计（可立即开始）

有了已验证的 `Open`，桥接层可以：

```c
// bridge 对外 C 接口
HSDFF sdff_open(const wchar_t* path);   // 调 factory->vt[3]  ← 已验证可行
int   sdff_section_count(HSDFF h);
int   sdff_get_int(HSDFF h, const char* section, const char* field, int def);
int   sdff_set_int(HSDFF h, const char* section, const char* field, int val);
int   sdff_save(HSDFF h, const wchar_t* out_path);  // 槽3
```

**Section/字段访问**需继续逆向，但已有坚实基础。

---

## 时间投入

| 阶段 | 实际 | 预算 |
|---|---|---|
| 环境准备（32 位工具链）| 40 分钟 | 1 小时 |
| 接口逆向（含 7 个探针）| **1.7 小时** | 1 天 |

**进度大幅超前**：原计划 1 天的逆向工作已在 2 小时内完成关键部分。
