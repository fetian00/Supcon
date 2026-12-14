/* 探针 3：使用正确的调用签名
 *
 * 反汇编确认：
 *   HRESULT __stdcall CreateSDFFFactory(void** ppOut);
 *     - [ebp+8] 是 ppOut
 *     - 若 ppOut == NULL → 返回 E_INVALIDARG (0x80070057)
 *     - 否则 *ppOut = 0x1004add8 (工厂对象 vtable 地址)
 *     - 返回 S_OK (0)
 *
 *   HRESULT __stdcall CreateObjectFactory(void** ppOut);  同样的模式
 *
 * 目标：
 *   1. 正确调用两个工厂函数
 *   2. dump 工厂对象 vtable
 *   3. 猜测并试探 vtable 方法（先 dump，不盲调）
 */
#include <windows.h>
#include <cstdio>
#include <cstdint>

typedef HRESULT (__stdcall *pfn_CreateFactory)(void** ppOut);

static bool can_read(const void* p, size_t n = 4) {
    if (!p) return false;
    MEMORY_BASIC_INFORMATION mbi;
    if (VirtualQuery(p, &mbi, sizeof(mbi)) == 0) return false;
    if (mbi.State != MEM_COMMIT) return false;
    DWORD prot = mbi.Protect;
    if ((prot & PAGE_NOACCESS) || (prot & PAGE_GUARD)) return false;
    return (prot & (PAGE_READONLY | PAGE_READWRITE | PAGE_WRITECOPY |
                    PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE |
                    PAGE_EXECUTE_WRITECOPY)) != 0;
}

static bool can_exec(const void* p) {
    if (!p) return false;
    MEMORY_BASIC_INFORMATION mbi;
    if (VirtualQuery(p, &mbi, sizeof(mbi)) == 0) return false;
    if (mbi.State != MEM_COMMIT) return false;
    DWORD prot = mbi.Protect;
    return (prot & (PAGE_EXECUTE | PAGE_EXECUTE_READ |
                    PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY)) != 0;
}

/* 把 VA 换算成 DLL 内 RVA（便于对照 IDA/objdump） */
static uintptr_t g_dll_base = 0;
static uintptr_t to_rva(const void* p) {
    if (!g_dll_base || !p) return 0;
    return (uintptr_t)p - g_dll_base;
}

static void dump_obj(const char* label, void* obj, int n = 20) {
    printf("  %s = %p", label, obj);
    if (obj && g_dll_base) printf("   [RVA 0x%X]", (unsigned)to_rva(obj));
    printf("\n");
    if (!obj) return;
    if (!can_read(obj, 4)) { printf("    ⚠ 对象不可读\n"); return; }

    uintptr_t vptr = *(uintptr_t*)obj;
    printf("    首字段(vtable) = %p", (void*)vptr);
    if (g_dll_base) printf("   [RVA 0x%X]", (unsigned)to_rva((void*)vptr));
    printf("\n");

    void** vtbl = (void**)vptr;
    if (!can_read(vtbl, n * 4)) { printf("    ⚠ vtable 不可读\n"); return; }

    for (int i = 0; i < n; i++) {
        void* fn = vtbl[i];
        const char* tag = !fn ? " NULL" : (can_exec(fn) ? " <code>" : " <?>");
        printf("      [%2d] %p", i, fn);
        if (fn && g_dll_base) printf("   [RVA 0x%X]", (unsigned)to_rva(fn));
        printf("%s\n", tag);
    }
}

int wmain(int argc, wchar_t** argv) {
    int howmany = (argc > 1) ? _wtoi(argv[1]) : 20;

    printf("=== SDFFD.dll 探针 3（正确签名）===\n");
    printf("ptr=%d bit\n\n", (int)(sizeof(void*) * 8));

    SetDllDirectoryW(L"C:\\Users\\Lenovo\\Desktop\\SDFF2XML工具new");
    HMODULE h = LoadLibraryW(L"SDFFD.dll");
    if (!h) { printf("LoadLibrary 失败 err=%lu\n", GetLastError()); return 1; }
    g_dll_base = (uintptr_t)h;
    printf("LoadLibrary OK  base=%p\n\n", (void*)h);

    // ---- CreateSDFFFactory ----
    printf("=== CreateSDFFFactory(void** ppOut) ===\n");
    void* pSdff = nullptr;
    HRESULT hr = E_FAIL;
    if (auto f = (pfn_CreateFactory)GetProcAddress(h, "CreateSDFFFactory")) {
        // 先测 NULL 参数行为（应为 E_INVALIDARG）
        printf("  传 NULL: ");
        fflush(stdout);
        HRESULT hrNull = f(nullptr);
        printf("hr=0x%08lX %s\n", (unsigned long)hrNull,
               hrNull == 0x80070057 ? "(E_INVALIDARG，符合预期)" : "");
        fflush(stdout);

        // 正确调用
        printf("  传 &pSdff: ");
        fflush(stdout);
        hr = f(&pSdff);
        printf("hr=0x%08lX  pSdff=%p\n", (unsigned long)hr, pSdff);
        fflush(stdout);

        if (SUCCEEDED(hr) && pSdff) {
            dump_obj("SDFF 工厂对象", pSdff, howmany);
        }
    }

    // ---- CreateObjectFactory ----
    printf("\n=== CreateObjectFactory(void** ppOut) ===\n");
    void* pObjF = nullptr;
    if (auto f = (pfn_CreateFactory)GetProcAddress(h, "CreateObjectFactory")) {
        HRESULT hr2 = f(&pObjF);
        printf("  hr=0x%08lX  pObjF=%p\n", (unsigned long)hr2, pObjF);
        fflush(stdout);
        if (SUCCEEDED(hr2) && pObjF) {
            dump_obj("Object 工厂对象", pObjF, howmany);
        }
    }

    // 不 FreeLibrary：工厂是静态单例，释放可能不安全
    printf("\n=== 完成（不 FreeLibrary，工厂为静态单例）===\n");
    return 0;
}

