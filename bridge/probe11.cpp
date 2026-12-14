/* probe11.cpp —— 判定 DLL 是否具备「写回 SDFF」能力
 *
 * 已知：
 *   · factory->vt[3](path, NULL, 1, &obj)  → 打开文件成功（含 GENERIC_WRITE）
 *   · factory->vt[4](path, &reader)        → 另一路径，也成功
 *
 * 关键问题：DLL 能不能「写出 .template 文件」？
 *
 * 检测方法：
 *   Hook CreateFileW / WriteFile，然后：
 *     a) 调 factory->vt[4](源文件, &reader)  —— 看是否只读
 *     b) 对 reader 的槽 3 调用（已确认内含 WriteFile）—— 看能否写出
 *   通过 hook 日志判断是否真的发生了写文件。
 */
#include <windows.h>
#include <cstdio>
#include <cstdint>

typedef HRESULT (__stdcall *pfn_CreateFactory)(void** ppOut);
typedef HRESULT (__thiscall *pfn_2)(void*, void*, void*);
typedef HRESULT (__thiscall *pfn_1)(void*, void*);
typedef HRESULT (__thiscall *pfn_3)(void*, void*, void*, void*);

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
static void dump_vt(const char* label, void* obj, int n) {
    printf("  %s = %p\n", label, obj);
    if (!obj || !can_read(obj)) return;
    void** vt = *(void***)obj;
    printf("    vtable RVA 0x%X\n", (unsigned)((uintptr_t)vt - g_base));
    for (int i = 0; i < n; i++) {
        void* f = vt[i];
        if (!f) { printf("      [%2d] NULL\n", i); continue; }
        printf("      [%2d] RVA 0x%05X%s\n", i,
               (unsigned)((uintptr_t)f - g_base), can_exec(f) ? "" : " (非代码)");
    }
}

int wmain(int argc, wchar_t** argv) {
    printf("=== probe11：判定 DLL 写回能力 ===\n\n");

    const wchar_t* srcFile =
        L"C:\\Users\\Lenovo\\Doubao\\chats\\2026-10-10\\new-chat\\"
        L"山东联泓_HMI解析\\01_HMI提取文件\\UserTemplate\\位号面板\\MANUAL块.template";

    // 装 IAT Hook（记录所有文件操作）
    HMODULE hHook = LoadLibraryW(L"hook_iat.dll");
    if (!hHook) { printf("hook dll 加载失败\n"); return 1; }
    auto install = (int (*)(uintptr_t))GetProcAddress(hHook, "hook_install");
    auto uninst = (void (*)())GetProcAddress(hHook, "hook_uninstall");

    SetDllDirectoryW(L"C:\\Users\\Lenovo\\Desktop\\SDFF2XML工具");
    HMODULE h = LoadLibraryW(L"SDFFD.dll");
    if (!h) return 1;
    g_base = (uintptr_t)h;

    if (install) {
        int r = install(g_base);
        printf("hook 安装 = 0x%X\n\n", r);
    }

    void* factory = nullptr;
    ((pfn_CreateFactory)GetProcAddress(h, "CreateSDFFFactory"))(&factory);
    if (!factory) { printf("工厂失败\n"); return 1; }
    void** fvt = *(void***)factory;

    // ---- 路径 A: vt[4](path, &out) ----
    printf("--- A: factory->vt[4](path, &out) ---\n");
    void* a1 = nullptr;
    fflush(stdout);
    HRESULT hr = ((pfn_2)fvt[4])(factory, (void*)srcFile, &a1);
    printf("  hr=0x%08lX out=%p\n", (unsigned long)hr, a1);
    fflush(stdout);

    if (SUCCEEDED(hr) && a1) {
        dump_vt("A 产物", a1, 12);
        void** avt = *(void***)a1;

        // 试槽 3（疑似 Save，内含 WriteFile）
        printf("\n  --- A->vt[3](buf, len, NULL) 试探 ---\n");
        fflush(stdout);
        char dummy[64] = {0};
        HRESULT r3 = ((pfn_3)avt[3])(a1, dummy, (void*)64, nullptr);
        printf("    hr=0x%08lX\n", (unsigned long)r3);
        fflush(stdout);
    }

    // ---- 路径 B: vt[3](path,NULL,1,&out) ----
    printf("\n--- B: factory->vt[3](path, NULL, 1, &out) ---\n");
    void* b1 = nullptr;
    fflush(stdout);
    hr = ((pfn_3)fvt[3])(factory, (void*)srcFile, nullptr, (void*)1);
    printf("  hr=0x%08lX\n", (unsigned long)hr);
    fflush(stdout);

    if (uninst) uninst();
    printf("\n=== 完成 ===\n");
    return 0;
}
