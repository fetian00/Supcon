/* hook_io.cpp —— 32 位 API Hook DLL
 *
 * 目的：精确找出「哪个 vtable 槽位调用了 CreateFileW」。
 *
 * 方法：Inline Hook CreateFileW（改写函数前 5 字节为 jmp），
 *       记录调用时的返回地址 + 文件名，写入日志文件。
 *
 * 用法：
 *   1. 编译成 hook_io.dll
 *   2. 用 detour 注入到 目标进程（或让目标进程 LoadLibrary 加载）
 *   3. 运行 probe5.exe（调用 DLL 接口），Hook 会记录所有 CreateFileW
 *   4. 读日志，看调用栈里的返回地址 → 对应 vtable 槽位
 *
 * 简化版：不注入，而是让 probe5.exe 自己 LoadLibrary(hook_io.dll)。
 */
#include <windows.h>
#include <cstdio>
#include <cstdint>
#include <cstring>

typedef HANDLE (WINAPI *pfn_CreateFileW)(
    LPCWSTR, DWORD, DWORD, LPSECURITY_ATTRIBUTES, DWORD, DWORD, HANDLE);
typedef BOOL (WINAPI *pfn_WriteFile)(
    HANDLE, LPCVOID, DWORD, LPDWORD, LPOVERLAPPED);

static pfn_CreateFileW g_real_CreateFileW = nullptr;
static pfn_WriteFile   g_real_WriteFile = nullptr;
static FILE* g_log = nullptr;
static uintptr_t g_dll_base = 0;
static CRITICAL_SECTION g_cs;

static void log_open(const char* fn) {
    if (!g_log) {
        g_log = fopen("hook_io.log", "w");
        if (!g_log) return;
    }
    EnterCriticalSection(&g_cs);
    SYSTEMTIME st;
    GetLocalTime(&st);
    fprintf(g_log, "[%02d:%02d:%02d.%03d] %s\n",
            st.wHour, st.wMinute, st.wSecond, st.wMilliseconds, fn);
    fflush(g_log);
    LeaveCriticalSection(&g_cs);
}

static void log_call(const char* api, LPCWSTR path) {
    if (!g_log) return;
    EnterCriticalSection(&g_cs);
    // 调用者返回地址
    void* caller = __builtin_return_address(1);
    uintptr_t rva = caller && g_dll_base
                    ? (uintptr_t)caller - g_dll_base : 0;
    fprintf(g_log, "  %s  caller=%p  RVA=0x%X  path=%ls\n",
            api, caller, (unsigned)rva, path ? path : L"(null)");
    fflush(g_log);
    LeaveCriticalSection(&g_cs);
}

// ---- Hook 实现：改写前 5 字节为 E9 rel32 ----
struct HookPatch {
    void* target;
    BYTE  orig[8];
    BYTE  patch[8];
    bool  installed;
};

static bool install_hook(void* target, void* detour, HookPatch& hp) {
    if (!target || !detour) return false;
    hp.target = target;
    memcpy(hp.orig, target, 8);

    // E9 xx xx xx xx  → jmp rel32
    hp.patch[0] = 0xE9;
    int32_t rel = (int32_t)((uintptr_t)detour - ((uintptr_t)target + 5));
    memcpy(hp.patch + 1, &rel, 4);

    DWORD oldProt = 0;
    if (!VirtualProtect(target, 8, PAGE_EXECUTE_READWRITE, &oldProt)) {
        return false;
    }
    memcpy(target, hp.patch, 5);
    VirtualProtect(target, 8, oldProt, &oldProt);
    FlushInstructionCache(GetCurrentProcess(), target, 8);
    hp.installed = true;
    return true;
}

static void remove_hook(HookPatch& hp) {
    if (!hp.installed) return;
    DWORD oldProt = 0;
    VirtualProtect(hp.target, 8, PAGE_EXECUTE_READWRITE, &oldProt);
    memcpy(hp.target, hp.orig, 8);
    VirtualProtect(hp.target, 8, oldProt, &oldProt);
    FlushInstructionCache(GetCurrentProcess(), hp.target, 8);
    hp.installed = false;
}

// ---- Detour 函数 ----
static HookPatch g_patch_CreateFileW;
static HookPatch g_patch_WriteFile;

// trampoline：需要执行原函数前 5 字节再跳回
static BYTE g_tramp_CreateFileW[32];
static BYTE g_tramp_WriteFile[32];

static void build_trampoline(HookPatch& hp, BYTE* tramp) {
    memcpy(tramp, hp.orig, 5);
    // jmp target+5
    tramp[5] = 0xE9;
    int32_t back = (int32_t)((uintptr_t)hp.target + 5 - ((uintptr_t)tramp + 10));
    memcpy(tramp + 6, &back, 4);
}

static HANDLE WINAPI detour_CreateFileW(
    LPCWSTR path, DWORD access, DWORD share,
    LPSECURITY_ATTRIBUTES sa, DWORD disp, DWORD flags, HANDLE tmpl)
{
    log_call("CreateFileW", path);
    // 调 trampoline
    DWORD oldProt = 0;
    VirtualProtect(g_tramp_CreateFileW, 32, PAGE_EXECUTE_READWRITE, &oldProt);
    typedef HANDLE (WINAPI *fn)(LPCWSTR, DWORD, DWORD, LPSECURITY_ATTRIBUTES,
                               DWORD, DWORD, HANDLE);
    fn real = (fn)g_tramp_CreateFileW;
    return real(path, access, share, sa, disp, flags, tmpl);
}

static BOOL WINAPI detour_WriteFile(
    HANDLE h, LPCVOID buf, DWORD n, LPDWORD written, LPOVERLAPPED ov)
{
    log_call("WriteFile", L"(handle-based)");
    typedef BOOL (WINAPI *fn)(HANDLE, LPCVOID, DWORD, LPDWORD, LPOVERLAPPED);
    fn real = (fn)g_tramp_WriteFile;
    return real(h, buf, n, written, ov);
}

// ---- 导出：由宿主进程调用 ----
extern "C" __declspec(dllexport)
int hook_install(uintptr_t dllBase) {
    g_dll_base = dllBase;
    InitializeCriticalSection(&g_cs);
    log_open("hook");

    HMODULE k32 = GetModuleHandleW(L"kernel32.dll");
    if (!k32) return 0;

    void* cfw = (void*)GetProcAddress(k32, "CreateFileW");
    void* wf  = (void*)GetProcAddress(k32, "WriteFile");

    g_real_CreateFileW = (pfn_CreateFileW)cfw;
    g_real_WriteFile = (pfn_WriteFile)wf;

    int ok = 0;
    if (install_hook(cfw, (void*)detour_CreateFileW, g_patch_CreateFileW)) {
        build_trampoline(g_patch_CreateFileW, g_tramp_CreateFileW);
        ok |= 1;
        log_open("CreateFileW hooked");
    }
    if (install_hook(wf, (void*)detour_WriteFile, g_patch_WriteFile)) {
        build_trampoline(g_patch_WriteFile, g_tramp_WriteFile);
        ok |= 2;
        log_open("WriteFile hooked");
    }
    return ok;
}

extern "C" __declspec(dllexport)
void hook_uninstall() {
    remove_hook(g_patch_CreateFileW);
    remove_hook(g_patch_WriteFile);
    if (g_log) { fclose(g_log); g_log = nullptr; }
}

BOOL WINAPI DllMain(HINSTANCE, DWORD, LPVOID) {
    return TRUE;
}
