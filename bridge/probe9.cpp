/* probe9.cpp —— 精确调 Reader 槽 7（ret 0xc = 3 参数）
 *
 * 签名推断：HRESULT __thiscall f(this, p1, p2, p3)  // p3 可能是 out
 *
 * 反汇编线索（槽7 @ 0x6780）：
 *   push 0x10042cf8            ← 字符串常量
 *   mov eax, [ebp+0xc]         ← p2
 *   push eax
 *   call 0x1860                ← 字符串比较/构造
 *   ... call eax               ← 虚调用
 *
 * 组合试探：
 *   A. (this, ptr, ptr, ptr)   —— 3 个指针
 *   B. (this, idx, ptr, len)   —— 常见「按索引读」模式
 */
#include <windows.h>
#include <cstdio>
#include <cstdint>

typedef HRESULT (__stdcall *pfn_CreateFactory)(void** ppOut);
typedef HRESULT (__thiscall *pfn_open)(
    void*, const wchar_t*, void*, unsigned char, void**);

static bool can_read(const void* p) {
    MEMORY_BASIC_INFORMATION m;
    if (!p || !VirtualQuery(p, &m, sizeof(m))) return false;
    if (m.State != MEM_COMMIT) return false;
    DWORD pr = m.Protect;
    if (pr & PAGE_NOACCESS || pr & PAGE_GUARD) return false;
    return (pr & (PAGE_READONLY|PAGE_READWRITE|PAGE_WRITECOPY|
                  PAGE_EXECUTE_READ|PAGE_EXECUTE_READWRITE|
                  PAGE_EXECUTE_WRITECOPY)) != 0;
}
static bool can_exec(const void* p) {
    MEMORY_BASIC_INFORMATION m;
    if (!p || !VirtualQuery(p, &m, sizeof(m))) return false;
    if (m.State != MEM_COMMIT) return false;
    return (m.Protect & (PAGE_EXECUTE|PAGE_EXECUTE_READ|
                         PAGE_EXECUTE_READWRITE|PAGE_EXECUTE_WRITECOPY)) != 0;
}

static uintptr_t g_base = 0;

typedef HRESULT (__thiscall *fn3)(void*, void*, void*, void*);

int wmain() {
    printf("=== probe9：Reader 槽 7（3 参数）===\n\n");

    const wchar_t* srcFile =
        L"C:\\Users\\Lenovo\\Doubao\\chats\\2026-10-10\\new-chat\\"
        L"山东联泓_HMI解析\\01_HMI提取文件\\UserTemplate\\位号面板\\MANUAL块.template";

    SetDllDirectoryW(L"C:\\Users\\Lenovo\\Desktop\\SDFF2XML工具");
    HMODULE h = LoadLibraryW(L"SDFFD.dll");
    if (!h) return 1;
    g_base = (uintptr_t)h;

    void* factory = nullptr;
    ((pfn_CreateFactory)GetProcAddress(h, "CreateSDFFFactory"))(&factory);
    if (!factory) return 1;
    void** fvt = *(void***)factory;

    void* reader = nullptr;
    HRESULT hr = ((pfn_open)fvt[3])(factory, srcFile, nullptr, 1, &reader);
    printf("打开: hr=0x%08lX reader=%p\n\n", (unsigned long)hr, reader);
    if (FAILED(hr) || !reader) return 1;

    void** rvt = *(void***)reader;
    void* fn = rvt[7];
    printf("槽7 RVA 0x%05X\n\n", (unsigned)((uintptr_t)fn - g_base));

    // 试 A: 三个指针，第三个作为 out
    printf("--- A: (reader, nameBuf, NULL, &out) ---\n");
    wchar_t nameBuf[256] = L"Shape";
    void* out = nullptr;
    fflush(stdout);
    hr = ((fn3)fn)(reader, nameBuf, nullptr, &out);
    printf("  hr=0x%08lX out=%p\n", (unsigned long)hr, out);
    fflush(stdout);
    if (SUCCEEDED(hr) && out && can_read(out)) {
        printf("  产物 vtable RVA 0x%X\n",
               (unsigned)((*(uintptr_t*)out) - g_base));
    }

    // 试 B: 索引方式
    printf("\n--- B: (reader, (void*)0, &out, NULL) ---\n");
    void* out2 = nullptr;
    fflush(stdout);
    hr = ((fn3)fn)(reader, (void*)0, &out2, nullptr);
    printf("  hr=0x%08lX out=%p\n", (unsigned long)hr, out2);
    fflush(stdout);

    // 试 C: 常用 SDFF section 名
    printf("\n--- C: 各 Section 名 ---\n");
    const wchar_t* names[] = {L"DocInfo", L"PageInfo", L"Shape", L"Tag", L"Text", L"Image"};
    for (int i = 0; i < 6; i++) {
        void* o = nullptr;
        printf("  '%ls': ", names[i]);
        fflush(stdout);
        HRESULT r = ((fn3)fn)(reader, (void*)names[i], nullptr, &o);
        printf("hr=0x%08lX out=%p", (unsigned long)r, o);
        if (SUCCEEDED(r) && o && can_read(o)) {
            printf("  vtable RVA 0x%X", (unsigned)((*(uintptr_t*)o) - g_base));
        }
        printf("\n");
        fflush(stdout);
    }

    printf("\n=== 完成 ===\n");
    return 0;
}
