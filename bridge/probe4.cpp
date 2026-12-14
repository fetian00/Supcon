/* 探针 4：动态验证 vtable 槽位语义
 *
 * 已确认：
 *   SDFF 工厂 vtable [0]=QueryInterface [1]=AddRef [2]=Release
 *   [3] HRESULT (this, p1, p2, void** ppOut)   // 4 参，push 0x40 分配
 *   [4] HRESULT (this, void** ppOut)           // 2 参，push 0x40 分配  ← 疑似 CreateWriter
 *   [5] HRESULT (this, p1)                     // 1 参
 *
 * 试验：
 *   A. 调 [4](factory, &out) → 拿到对象，dump 其 vtable
 *   B. 对拿到的对象，逐个槽位试探（只在能识别签名时）
 *
 * 安全：每个调用前确认参数合法；用 SEH 不便（MinGW），
 *       改为逐步调用 + 立即打印，崩溃时能从输出定位。
 */
#include <windows.h>
#include <cstdio>
#include <cstdint>

typedef HRESULT (__stdcall *pfn_CreateFactory)(void** ppOut);
typedef HRESULT (__stdcall *pfn_vt2)(void* self, void** ppOut);
typedef HRESULT (__stdcall *pfn_vt1)(void* self, void* p1);
typedef HRESULT (__stdcall *pfn_vt3)(void* self, void* p1, void* p2, void** ppOut);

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
static void dump_vt(const char* label, void* obj, int n = 16) {
    printf("  %s = %p\n", label, obj);
    if (!obj || !can_read(obj)) { printf("    (不可读)\n"); return; }
    void** vt = *(void***)obj;
    printf("    vtable = %p  (RVA 0x%X)\n", (void*)vt, (unsigned)((uintptr_t)vt - g_base));
    if (!can_read(vt)) return;
    for (int i = 0; i < n; i++) {
        void* f = vt[i];
        printf("      [%2d] %p", i, f);
        if (f && g_base) printf("  RVA 0x%X", (unsigned)((uintptr_t)f - g_base));
        printf("%s\n", !f ? " NULL" : (can_exec(f) ? " <code>" : " <?>"));
    }
}

int wmain(int argc, wchar_t** argv) {
    printf("=== 探针 4：vtable 动态验证 ===\n\n");
    SetDllDirectoryW(L"C:\\Users\\Lenovo\\Desktop\\SDFF2XML工具");
    HMODULE h = LoadLibraryW(L"SDFFD.dll");
    if (!h) { printf("LoadLibrary 失败 %lu\n", GetLastError()); return 1; }
    g_base = (uintptr_t)h;
    printf("DLL base = %p\n\n", (void*)h);

    void* factory = nullptr;
    auto mk = (pfn_CreateFactory)GetProcAddress(h, "CreateSDFFFactory");
    HRESULT hr = mk(&factory);
    printf("CreateSDFFFactory -> hr=0x%08lX factory=%p\n\n",
           (unsigned long)hr, factory);
    if (FAILED(hr) || !factory) return 1;

    void** vt = *(void***)factory;

    // ---- A. 调 [4](factory, &out) ----
    printf("--- A. 调用 vtable[4](factory, &out) ---\n");
    void* obj4 = nullptr;
    fflush(stdout);
    hr = ((pfn_vt2)vt[4])(factory, &obj4);
    printf("  hr=0x%08lX  out=%p\n", (unsigned long)hr, obj4);
    fflush(stdout);
    if (SUCCEEDED(hr) && obj4) dump_vt("vtable[4] 产物", obj4, 16);

    // ---- B. 调 [3](factory, p1, p2, &out)，参数先传 NULL 探行为 ----
    printf("\n--- B. 调用 vtable[3](factory, NULL, NULL, &out) ---\n");
    void* obj3 = nullptr;
    fflush(stdout);
    hr = ((pfn_vt3)vt[3])(factory, nullptr, nullptr, &obj3);
    printf("  hr=0x%08lX  out=%p\n", (unsigned long)hr, obj3);
    fflush(stdout);
    if (SUCCEEDED(hr) && obj3) dump_vt("vtable[3] 产物", obj3, 16);

    // ---- C. 调 [5](factory, NULL) ----
    printf("\n--- C. 调用 vtable[5](factory, NULL) ---\n");
    fflush(stdout);
    hr = ((pfn_vt1)vt[5])(factory, nullptr);
    printf("  hr=0x%08lX\n", (unsigned long)hr);
    fflush(stdout);

    printf("\n=== 完成 ===\n");
    return 0;
}
