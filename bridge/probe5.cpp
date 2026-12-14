/* probe5.cpp —— 加载 Hook + 试探接口，精确定位 Open/Save 槽位
 *
 * 流程：
 *   1. 加载 hook_iat.dll，安装 CreateFileW/WriteFile hook
 *   2. 通过 SDFFD.dll 接口创建对象（vt[3]）
 *   3. 对对象 vm[3] 传入真实的 .template 路径尝试 Save/Open
 *   4. 看 hook 日志里哪个 RVA 调用了 CreateFileW
 *
 * 关键：hook 日志里记录的 caller RVA 直接对应 DLL 内函数地址，
 *       与 vtable 槽位 RVA 比对即可确定语义。
 */
#include <windows.h>
#include <cstdio>
#include <cstdint>

typedef HRESULT (__stdcall *pfn_CreateFactory)(void** ppOut);
typedef HRESULT (__stdcall *pfn_vt4)(void*, void*, void*, void**);
typedef HRESULT (__stdcall *pfn_vt3)(void*, void*, void*, void**);
typedef HRESULT (__stdcall *pfn_1w)(void*, const wchar_t*);
typedef HRESULT (__stdcall *pfn_2w)(void*, const wchar_t*, int);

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
        printf("      [%2d] RVA 0x%X%s\n", i,
               (unsigned)((uintptr_t)f - g_base),
               can_exec(f) ? "" : " (非代码)");
    }
}

int wmain(int argc, wchar_t** argv) {
    printf("=== probe5：Hook + 接口试探 ===\n\n");

    // 目标文件
    const wchar_t* srcFile =
        L"C:\\Users\\Lenovo\\Doubao\\chats\\2026-10-10\\new-chat\\"
        L"山东联泓_HMI解析\\01_HMI提取文件\\UserTemplate\\位号面板\\MANUAL块.template";

    // 1. 安装 hook
    printf("[1] 加载 hook_iat.dll\n");
    HMODULE hHook = LoadLibraryW(L"hook_iat.dll");
    if (!hHook) {
        printf("    LoadLibrary 失败 %lu\n", GetLastError());
        return 1;
    }
    typedef int  (*fn_install)(uintptr_t);
    typedef void (*fn_uninstall)();
    auto install = (fn_install)GetProcAddress(hHook, "hook_install");
    auto uninst  = (fn_uninstall)GetProcAddress(hHook, "hook_uninstall");
    if (!install) { printf("    找不到 hook_install\n"); return 1; }

    // 2. 加载 SDFFD.dll
    printf("[2] 加载 SDFFD.dll\n");
    SetDllDirectoryW(L"C:\\Users\\Lenovo\\Desktop\\SDFF2XML工具");
    HMODULE hSdff = LoadLibraryW(L"SDFFD.dll");
    if (!hSdff) { printf("    失败 %lu\n", GetLastError()); return 1; }
    g_base = (uintptr_t)hSdff;
    printf("    base = %p\n", hSdff);

    int hooked = install(g_base);
    printf("    hook 安装结果 = 0x%X（1=CreateFileW 2=WriteFile 3=都要）\n\n", hooked);

    // 3. 创建工厂
    printf("[3] CreateSDFFFactory\n");
    void* factory = nullptr;
    auto mk = (pfn_CreateFactory)GetProcAddress(hSdff, "CreateSDFFFactory");
    HRESULT hr = mk(&factory);
    printf("    hr=0x%08lX factory=%p\n\n", (unsigned long)hr, factory);
    if (FAILED(hr) || !factory) { if (uninst) uninst(); return 1; }

    void** fvt = *(void***)factory;

    // 4. 创建对象（vt[3]，NULL,NULL）
    printf("[4] factory->vt[3](NULL, NULL, &obj)\n");
    void* obj = nullptr;
    fflush(stdout);
    hr = ((pfn_vt4)fvt[3])(factory, nullptr, nullptr, &obj);
    printf("    hr=0x%08lX obj=%p\n", (unsigned long)hr, obj);
    fflush(stdout);
    if (FAILED(hr) || !obj) { if (uninst) uninst(); return 1; }

    dump_vt("[4] 得到的对象", obj, 16);
    void** ovt = *(void***)obj;
    printf("\n");

    // 5. 试探对象方法 —— 每个都传 srcFile 作为第一个参数
    //    观察哪个调用触发了 CreateFileW（hook 日志会显示 RVA）
    printf("[5] 逐一试探对象 vtable 槽位（传文件路径）\n");
    printf("    目标文件: %ls\n\n", srcFile);

    for (int i = 3; i < 16; i++) {
        void* fnp = ovt[i];
        if (!fnp || !can_exec(fnp)) continue;

        printf("  --- 试 vm[%d] (RVA 0x%X) ---\n", i,
               (unsigned)((uintptr_t)fnp - g_base));
        fflush(stdout);

        // 以最宽松的方式调用：3 个参数全传路径（多余的参数无害，仅浪费栈）
        // 注意：这是试探，可能崩溃，故逐个进行且立即刷日志
        typedef HRESULT (__stdcall *fn_xxx)(void*, const void*, const void*, void*);
        HRESULT r = ((fn_xxx)fnp)(obj, (const void*)srcFile,
                                  (const void*)srcFile, nullptr);
        printf("    返回 hr=0x%08lX\n", (unsigned long)r);
        fflush(stdout);

        // 主动刷新 hook 日志（log 用 fflush 已写入）
        Sleep(30);
    }

    printf("\n[6] 卸载 hook，输出日志\n");
    if (uninst) uninst();

    // 读日志
    FILE* f = fopen("hook_iat.log", "r");
    if (f) {
        printf("\n=== hook_iat.log ===\n");
        char line[512];
        int cnt = 0;
        while (fgets(line, sizeof(line), f) && cnt < 80) {
            printf("%s", line);
            cnt++;
        }
        fclose(f);
    } else {
        printf("(无 hook 日志 —— 说明没有任何槽位调用 CreateFileW)\n");
    }

    printf("\n=== 完成 ===\n");
    return 0;
}
