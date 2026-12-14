/* hook_iat.cpp —— 用 IAT Hook 替代 Inline Hook（安全）
 *
 * 原因：
 *   kernel32!CreateFileW 是 6 字节跳转桩 `FF 25 xx xx xx xx`，
 *   用 5 字节 E9 覆盖会截断指令 → 崩溃。
 *
 * 方案：只改 SDFFD.dll 自己的导入表（IAT），
 *       不动任何代码字节，最安全。
 *
 * 原理：
 *   1. 找到 SDFFD.dll 的 IAT 中 CreateFileW / WriteFile 的槽位
 *   2. 把槽位值替换成我们的 detour 函数
 *   3. detour 记录日志后转调原函数
 */
#include <windows.h>
#include <cstdio>
#include <cstdint>
#include <cstring>

typedef HANDLE (WINAPI *pfn_CreateFileW)(
    LPCWSTR, DWORD, DWORD, LPSECURITY_ATTRIBUTES, DWORD, DWORD, HANDLE);
typedef BOOL (WINAPI *pfn_WriteFile)(
    HANDLE, LPCVOID, DWORD, LPDWORD, LPOVERLAPPED);
typedef HANDLE (WINAPI *pfn_CreateFileA)(
    LPCSTR, DWORD, DWORD, LPSECURITY_ATTRIBUTES, DWORD, DWORD, HANDLE);

static pfn_CreateFileW g_orig_CreateFileW = nullptr;
static pfn_WriteFile   g_orig_WriteFile = nullptr;
static pfn_CreateFileA g_orig_CreateFileA = nullptr;
static FILE*  g_log = nullptr;
static uintptr_t g_base = 0;
static CRITICAL_SECTION g_cs;
static bool g_cs_init = false;

/* MinGW 无 _ReturnAddress，用内联汇编取调用者的返回地址。
 * 在 32 位下，函数入口 [ebp+4] 即为返回地址。 */
static inline void* get_return_address() {
    void* ra;
    __asm__ __volatile__ ("movl 4(%%ebp), %0" : "=r"(ra));
    return ra;
}

static void ensure_log() {
    if (g_log) return;
    g_log = fopen("hook_iat.log", "w");
}
static void ensure_cs() {
    if (g_cs_init) return;
    InitializeCriticalSection(&g_cs);
    g_cs_init = true;
}

static void logit(const char* api, const void* caller, const wchar_t* path) {
    ensure_log();
    if (!g_log) return;
    ensure_cs();
    EnterCriticalSection(&g_cs);
    uintptr_t rva = (caller && g_base) ? (uintptr_t)caller - g_base : 0;
    fprintf(g_log, "%-12s caller=%p  RVA=0x%05X  path=%ls\n",
            api, caller, (unsigned)rva, path ? path : L"(null)");
    fflush(g_log);
    LeaveCriticalSection(&g_cs);
}

// ---- detour ----
static HANDLE WINAPI my_CreateFileW(
    LPCWSTR path, DWORD acc, DWORD sh, LPSECURITY_ATTRIBUTES sa,
    DWORD disp, DWORD flags, HANDLE tmpl)
{
    logit("CreateFileW", get_return_address(), path);
    return g_orig_CreateFileW(path, acc, sh, sa, disp, flags, tmpl);
}

static HANDLE WINAPI my_CreateFileA(
    LPCSTR path, DWORD acc, DWORD sh, LPSECURITY_ATTRIBUTES sa,
    DWORD disp, DWORD flags, HANDLE tmpl)
{
    logit("CreateFileA", get_return_address(), L"(ansi)");
    return g_orig_CreateFileA(path, acc, sh, sa, disp, flags, tmpl);
}

static BOOL WINAPI my_WriteFile(
    HANDLE h, LPCVOID buf, DWORD n, LPDWORD wr, LPOVERLAPPED ov)
{
    logit("WriteFile", get_return_address(), L"(h)");
    return g_orig_WriteFile(h, buf, n, wr, ov);
}

// ---- IAT patch ----
static int patch_iat(HMODULE mod, const char* importDll,
                     const char* funcName, void* newFn,
                     void** oldFnOut)
{
    if (!mod) return 0;
    BYTE* base = (BYTE*)mod;
    IMAGE_DOS_HEADER* dos = (IMAGE_DOS_HEADER*)base;
    if (dos->e_magic != IMAGE_DOS_SIGNATURE) return 0;
    IMAGE_NT_HEADERS* nt = (IMAGE_NT_HEADERS*)(base + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE) return 0;

    DWORD impRva = nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT].VirtualAddress;
    if (!impRva) return 0;

    IMAGE_IMPORT_DESCRIPTOR* imp =
        (IMAGE_IMPORT_DESCRIPTOR*)(base + impRva);

    for (; imp->Name; imp++) {
        const char* dllName = (const char*)(base + imp->Name);
        if (_stricmp(dllName, importDll) != 0) continue;

        IMAGE_THUNK_DATA* thunk = (IMAGE_THUNK_DATA*)(base + (imp->FirstThunk ? imp->FirstThunk : imp->OriginalFirstThunk));
        IMAGE_THUNK_DATA* orig = (IMAGE_THUNK_DATA*)(base + (imp->OriginalFirstThunk ? imp->OriginalFirstThunk : imp->FirstThunk));

        for (int i = 0; thunk[i].u1.Function; i++) {
            if (IMAGE_SNAP_BY_ORDINAL(orig[i].u1.Ordinal)) continue;
            IMAGE_IMPORT_BY_NAME* ibn =
                (IMAGE_IMPORT_BY_NAME*)(base + orig[i].u1.AddressOfData);
            if (strcmp((const char*)ibn->Name, funcName) != 0) continue;

            DWORD oldProt = 0;
            void** slot = (void**)&thunk[i].u1.Function;
            if (!VirtualProtect(slot, sizeof(void*), PAGE_READWRITE, &oldProt))
                return 0;
            if (oldFnOut) *oldFnOut = *slot;
            *slot = newFn;
            VirtualProtect(slot, sizeof(void*), oldProt, &oldProt);
            return 1;
        }
    }
    return 0;
}

extern "C" __declspec(dllexport)
int hook_install(uintptr_t dllBase) {
    g_base = dllBase;
    ensure_log();
    logit("=== hook start ===", nullptr, nullptr);

    HMODULE k32 = GetModuleHandleW(L"kernel32.dll");
    if (!k32) return 0;
    g_orig_CreateFileW = (pfn_CreateFileW)GetProcAddress(k32, "CreateFileW");
    g_orig_CreateFileA = (pfn_CreateFileA)GetProcAddress(k32, "CreateFileA");
    g_orig_WriteFile   = (pfn_WriteFile)GetProcAddress(k32, "WriteFile");

    int ok = 0;
    // 尝试多个可能的导入 DLL 名
    const char* dlls[] = {"KERNEL32.dll", "KERNEL32.DLL", "kernel32.dll",
                          "KERNELBASE.dll", "api-ms-win-core-file-l1-1-0.dll"};
    for (const char* d : dlls) {
        if (!(ok & 1) && patch_iat((HMODULE)dllBase, d, "CreateFileW",
                                   (void*)my_CreateFileW, (void**)&g_orig_CreateFileW))
            ok |= 1;
        if (!(ok & 2) && patch_iat((HMODULE)dllBase, d, "WriteFile",
                                   (void*)my_WriteFile, (void**)&g_orig_WriteFile))
            ok |= 2;
        if (!(ok & 4) && patch_iat((HMODULE)dllBase, d, "CreateFileA",
                                   (void*)my_CreateFileA, (void**)&g_orig_CreateFileA))
            ok |= 4;
    }
    logit("=== hook installed ===", nullptr, nullptr);
    return ok;
}

extern "C" __declspec(dllexport)
void hook_uninstall() {
    logit("=== hook end ===", nullptr, nullptr);
    if (g_log) { fclose(g_log); g_log = nullptr; }
}

BOOL WINAPI DllMain(HINSTANCE, DWORD, LPVOID) { return TRUE; }
